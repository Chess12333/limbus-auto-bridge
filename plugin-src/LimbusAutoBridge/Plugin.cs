using System;
using System.Collections.Generic;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using BepInEx;
using BepInEx.Logging;
using BepInEx.Unity.IL2CPP;
using UnityEngine;

namespace LimbusAutoBridge
{
    [BepInPlugin("com.limbus.autobridge", "Limbus Auto Bridge", "0.1.0")]
    public class AutoBridgePlugin : BasePlugin
    {
        internal static ManualLogSource L;

        public override void Load()
        {
            L = Log;
            L.LogInfo("LimbusAutoBridge 0.1.0 loading");

            // 关键：游戏对象只在主线程碰。这里挂一个 MonoBehaviour，
            // 由它的 Update 定期取样；HTTP 线程只读字符串快照。
            try
            {
                AddComponent<BridgeBehaviour>();
                L.LogInfo("BridgeBehaviour added");
            }
            catch (Exception e)
            {
                L.LogError("add component failed: " + e);
            }

            try
            {
                BridgeServer.Start();
                L.LogInfo("HTTP thread started on 127.0.0.1:8790");
            }
            catch (Exception e)
            {
                L.LogError("http start failed: " + e);
            }
        }
    }

    public class BridgeBehaviour : MonoBehaviour
    {
        private float _next;

        public BridgeBehaviour(IntPtr ptr) : base(ptr) { }

        public void Update()
        {
            try
            {
                float now = Time.unscaledTime;
                if (now < _next) return;
                _next = now + 0.25f;
                BridgeServer.Publish(StateCollector.Collect());
            }
            catch (Exception e)
            {
                BridgeServer.Publish("{\"ok\":false,\"error\":" + Json.Str(e.Message) + "}");
            }
        }
    }

    internal static class BridgeServer
    {
        private const int Port = 8790;
        private static volatile string _state = "{\"ok\":true,\"inStage\":false,\"note\":\"booting\"}";

        public static void Publish(string s)
        {
            if (!string.IsNullOrEmpty(s)) _state = s;
        }

        public static void Start()
        {
            var t = new Thread(Loop) { IsBackground = true, Name = "lab-http" };
            t.Start();
        }

        private static void Loop()
        {
            TcpListener listener = null;
            try
            {
                listener = new TcpListener(IPAddress.Loopback, Port);
                listener.Start();
            }
            catch (Exception e)
            {
                AutoBridgePlugin.L.LogError("tcp bind failed: " + e.Message);
                return;
            }

            while (true)
            {
                try
                {
                    using (var client = listener.AcceptTcpClient())
                    using (var stream = client.GetStream())
                    {
                        client.ReceiveTimeout = 3000;
                        var buf = new byte[2048];
                        int n = stream.Read(buf, 0, buf.Length);
                        if (n <= 0) continue;
                        var head = Encoding.ASCII.GetString(buf, 0, n);
                        string path = "/";
                        int sp = head.IndexOf(' ');
                        if (sp >= 0)
                        {
                            int sp2 = head.IndexOf(' ', sp + 1);
                            if (sp2 > sp) path = head.Substring(sp + 1, sp2 - sp - 1);
                        }
                        string body;
                        string ctype = "application/json; charset=utf-8";
                        int code = 200;
                        int q = path.IndexOf('?');
                        string query = q >= 0 ? path.Substring(q + 1) : "";
                        if (q >= 0) path = path.Substring(0, q);

                        if (path == "/state" || path == "/") body = _state;
                        else if (path == "/health") body = "{\"ok\":true}";
                        else if (path == "/probe") body = Introspect.Probe(Param(query, "q"));
                        else if (path == "/dump") body = Introspect.Dump(Param(query, "type"));
                        else if (path == "/dumpobj") body = Introspect.DumpObject(Param(query, "type"));
                        else if (path == "/team") body = TeamApi.Read();
                        else if (path == "/team/pick") body = TeamApi.Pick(Param(query, "ids"));
                        else { body = "{\"error\":\"404\"}"; code = 404; }

                        var bytes = Encoding.UTF8.GetBytes(body);
                        var header = "HTTP/1.1 " + code + " " + (code == 200 ? "OK" : "Not Found") + "\r\n" +
                                     "Content-Type: " + ctype + "\r\n" +
                                     "Content-Length: " + bytes.Length + "\r\n" +
                                     "Access-Control-Allow-Origin: *\r\n" +
                                     "Cache-Control: no-store\r\n" +
                                     "Connection: close\r\n\r\n";
                        var hb = Encoding.ASCII.GetBytes(header);
                        stream.Write(hb, 0, hb.Length);
                        stream.Write(bytes, 0, bytes.Length);
                        stream.Flush();
                    }
                }
                catch (Exception)
                {
                    Thread.Sleep(50);
                }
            }
        }

        private static string Param(string query, string key)
        {
            if (string.IsNullOrEmpty(query)) return "";
            foreach (var kv in query.Split('&'))
            {
                int eq = kv.IndexOf('=');
                if (eq < 0) continue;
                if (kv.Substring(0, eq) == key) return Uri.UnescapeDataString(kv.Substring(eq + 1));
            }
            return "";
        }
    }

    internal static class Json
    {
        public static string Str(string s)
        {
            if (s == null) return "null";
            var sb = new StringBuilder("\"");
            foreach (char c in s)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < 0x20) sb.Append("\\u").Append(((int)c).ToString("x4"));
                        else sb.Append(c);
                        break;
                }
            }
            return sb.Append('"').ToString();
        }
    }

    internal static class StateCollector
    {
        public static string Collect()
        {
            var parts = new System.Collections.Generic.List<string>();
            parts.Add("\"ok\":true");

            StageController stage = null;
            try { stage = StageController.Instance; } catch { }
            parts.Add("\"inStage\":" + (stage != null ? "true" : "false"));

            if (stage != null)
            {
                string phase = "NONE";
                try { phase = stage.Phase.ToString(); } catch { }
                parts.Add("\"phase\":" + Json.Str(phase));

                try { parts.Add("\"round\":" + stage.GetCurrentRound()); } catch { }

                try { parts.Add("\"running\":" + (stage.IsStageRunning ? "true" : "false")); } catch { }

                if (phase != "NONE")
                {
                    try { parts.Add("\"isWin\":" + (stage.IsWin ? "true" : "false")); } catch { }
                }
            }

            BattleObjectManager bom = null;
            try { bom = BattleObjectManager.Instance; } catch { }
            parts.Add("\"hasBattle\":" + (bom != null ? "true" : "false"));

            if (bom != null)
            {
                var units = new System.Collections.Generic.List<string>();
                try
                {
                    AppendUnits(units, bom, UNIT_FACTION.PLAYER);
                    AppendUnits(units, bom, UNIT_FACTION.ENEMY);
                }
                catch (Exception e) { parts.Add("\"unitError\":" + Json.Str(e.Message)); }
                parts.Add("\"units\":[" + string.Join(",", units) + "]");
            }

            return "{" + string.Join(",", parts) + "}";
        }

        private static void AppendUnits(System.Collections.Generic.List<string> units, BattleObjectManager bom, UNIT_FACTION faction)
        {
            var list = new Il2CppSystem.Collections.Generic.List<BattleUnitModel>();
            bom.LimtoFillModels(list, faction, false);
            for (int i = 0; i < list.Count; i++)
            {
                BattleUnitModel u = list[i];
                if (u == null) continue;
                var p = new System.Collections.Generic.List<string>();
                try { p.Add("\"id\":" + u.InstanceID); } catch { continue; }
                p.Add("\"side\":" + Json.Str(faction.ToString()));
                try { p.Add("\"hp\":" + u.Hp); } catch { }
                try { p.Add("\"maxHp\":" + u.MaxHp); } catch { }
                try { p.Add("\"mp\":" + u.Mp); } catch { }
                try { p.Add("\"pos\":" + Json.Str(u.Position.ToString())); } catch { }

                try
                {
                    var acts = u._actionList;
                    var slotList = new System.Collections.Generic.List<string>();
                    if (acts != null)
                    {
                        for (int a = 0; a < acts.Count; a++)
                        {
                            var act = acts[a];
                            var sp = new System.Collections.Generic.List<string>();
                            sp.Add("\"slot\":" + a);
                            try { sp.Add("\"done\":" + (act.IsDone ? "true" : "false")); } catch { }
                            try
                            {
                                var sk = act.Skill;
                                if (sk != null)
                                {
                                    sp.Add("\"skillId\":" + SkillInfo.Id(sk));
                                    var nm = SkillInfo.Name(sk);
                                    if (!string.IsNullOrEmpty(nm)) sp.Add("\"skillName\":" + Json.Str(nm));
                                }
                            }
                            catch { }
                            slotList.Add("{" + string.Join(",", sp) + "}");
                        }
                    }
                    p.Add("\"actions\":[" + string.Join(",", slotList) + "]");
                }
                catch { }

                units.Add("{" + string.Join(",", p) + "}");
            }
        }
    }

    internal static class TeamApi
    {
        /// <summary>读当前编队界面：开了没、选了几个、都是哪些人格。</summary>
        public static string Read()
        {
            var parts = new System.Collections.Generic.List<string>();
            try
            {
                var panel = UnityEngine.Object.FindObjectOfType<MainUI.FormationUIPanel>();
                parts.Add("\"open\":" + (panel != null ? "true" : "false"));
                if (panel == null) return "{" + string.Join(",", parts) + "}";

                var data = panel._panelData;
                parts.Add("\"hasData\":" + (data != null ? "true" : "false"));
                if (data == null) return "{" + string.Join(",", parts) + "}";

                var bd = data.TryCast<MainUI.StageBattleFormationPanelDataBase>();
                if (bd == null)
                {
                    parts.Add("\"error\":\"panelData 不是 StageBattleFormationPanelDataBase\"");
                    parts.Add("\"dataType\":" + Json.Str(data.GetType().Name));
                    return "{" + string.Join(",", parts) + "}";
                }

                parts.Add("\"selected\":" + bd.GetSelectedCount());

                var fu = bd.GetCurrentFormation();
                var form = fu.Formation;
                if (form == null) { parts.Add("\"error\":\"formation null\""); return "{" + string.Join(",", parts) + "}"; }

                var ids = form.GetPersonalityIdList();
                var list = new System.Collections.Generic.List<string>();
                if (ids != null)
                    for (int i = 0; i < ids.Count; i++) list.Add(ids[i].ToString());
                parts.Add("\"ids\":[" + string.Join(",", list) + "]");
                parts.Add("\"count\":" + list.Count);

                // 界面上可选的卡（顺序 = 屏幕上的 2x6）
                try
                {
                    var pl = panel._personalityList;
                    if (pl != null)
                    {
                        var avail = new System.Collections.Generic.List<string>();
                        for (int i = 0; i < 12; i++)
                        {
                            var item = pl.GetItem(i);
                            if (item == null) { avail.Add("null"); continue; }
                            int pid = -1;
                            try { pid = ReadPersonalityId(item); } catch { }
                            avail.Add(pid.ToString());
                        }
                        parts.Add("\"slots\":[" + string.Join(",", avail) + "]");
                    }
                }
                catch (Exception e) { parts.Add("\"slotsError\":" + Json.Str(e.Message)); }
            }
            catch (Exception e)
            {
                parts.Add("\"error\":" + Json.Str(e.GetType().Name + ": " + e.Message));
            }
            return "{" + string.Join(",", parts) + "}";
        }

        /// <summary>点某张卡（按人格 id 找）。走 UI 自己的 OnClickPortrait，和手点等价。</summary>
        public static string Pick(string idsCsv)
        {
            var parts = new System.Collections.Generic.List<string>();
            try
            {
                var panel = UnityEngine.Object.FindObjectOfType<MainUI.FormationUIPanel>();
                if (panel == null) return "{\"ok\":false,\"error\":\"编队界面没开\"}";
                var pl = panel._personalityList;
                if (pl == null) return "{\"ok\":false,\"error\":\"personalityList null\"}";

                var want = new System.Collections.Generic.HashSet<int>();
                foreach (var s in idsCsv.Split(','))
                {
                    int v;
                    if (int.TryParse(s.Trim(), out v)) want.Add(v);
                }
                if (want.Count == 0) return "{\"ok\":false,\"error\":\"没有合法 id\"}";

                int clicked = 0;
                for (int i = 0; i < 12; i++)
                {
                    var item = pl.GetItem(i);
                    if (item == null) continue;
                    int pid = ReadPersonalityId(item);
                    if (pid < 0 || !want.Contains(pid)) continue;
                    pl.OnClickPortrait(pid, false, item, false);
                    clicked++;
                }
                parts.Add("\"ok\":true");
                parts.Add("\"clicked\":" + clicked);
            }
            catch (Exception e)
            {
                parts.Add("\"ok\":false");
                parts.Add("\"error\":" + Json.Str(e.GetType().Name + ": " + e.Message));
            }
            return "{" + string.Join(",", parts) + "}";
        }

        /// <summary>从 FormationPersonalityUI 上反射找人格 id（字段名不确定，扫一遍）。</summary>
        private static int ReadPersonalityId(object ui)
        {
            foreach (var p in ui.GetType().GetProperties())
            {
                var n = p.Name.ToLowerInvariant();
                if (n == "personalityid" || n == "id" || n.EndsWith("personalityid"))
                {
                    try
                    {
                        var v = p.GetValue(ui);
                        if (v != null) return Convert.ToInt32(v);
                    }
                    catch { }
                }
            }
            foreach (var f in ui.GetType().GetFields())
            {
                var n = f.Name.ToLowerInvariant();
                if (n.Contains("personalityid"))
                {
                    try
                    {
                        var v = f.GetValue(ui);
                        if (v != null) return Convert.ToInt32(v);
                    }
                    catch { }
                }
            }
            return -1;
        }
    }

    internal static class SkillInfo
    {
        private static System.Reflection.PropertyInfo _idProp;
        private static System.Reflection.MethodInfo _nameMethod;
        private static bool _scanned;

        public static int Id(SkillModel sk)
        {
            try
            {
                var data = sk.skillData;
                if (data == null) return -1;
                if (!_scanned && _idProp == null)
                {
                    foreach (var p in data.GetType().GetProperties())
                    {
                        var n = p.Name.ToLowerInvariant();
                        if (n == "id" || n == "skillid") { _idProp = p; break; }
                    }
                }
                if (_idProp != null)
                {
                    var v = _idProp.GetValue(data);
                    if (v != null) return Convert.ToInt32(v);
                }
            }
            catch { }
            return -1;
        }

        public static string Name(SkillModel sk)
        {
            try
            {
                if (!_scanned && _nameMethod == null)
                {
                    _scanned = true;
                    foreach (var m in sk.GetType().GetMethods())
                    {
                        if (m.GetParameters().Length == 0 && m.Name.ToLowerInvariant().Contains("name"))
                        {
                            _nameMethod = m; break;
                        }
                    }
                }
                if (_nameMethod != null)
                {
                    var v = _nameMethod.Invoke(sk, null);
                    return v == null ? "" : v.ToString();
                }
            }
            catch { }
            return "";
        }
    }

    internal static class Introspect
    {
        public static string Probe(string q)
        {
            var sb = new StringBuilder("[");
            bool first = true;
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] types;
                try { types = asm.GetTypes(); } catch { continue; }
                foreach (var t in types)
                {
                    var full = t.FullName ?? t.Name;
                    if (!string.IsNullOrEmpty(q) && full.IndexOf(q, StringComparison.OrdinalIgnoreCase) < 0) continue;
                    if (!first) sb.Append(',');
                    first = false;
                    sb.Append(Json.Str(full));
                }
            }
            sb.Append(']');
            return sb.ToString();
        }

        public static string DumpObject(string name)
        {
            // 单例对象：读它的属性值（只读，逐条 try/catch）
            object obj = null;
            try
            {
                var t = Find(name);
                if (t != null)
                {
                    var inst = t.GetProperty("Instance", System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.Static);
                    if (inst != null) obj = inst.GetValue(null);
                }
            }
            catch (Exception e) { return "{\"error\":" + Json.Str(e.Message) + "}"; }
            if (obj == null) return "{\"error\":\"instance null\"}";

            var parts = new System.Collections.Generic.List<string>();
            parts.Add("\"type\":" + Json.Str(name));
            var vals = new System.Collections.Generic.List<string>();
            foreach (var p in obj.GetType().GetProperties())
            {
                if (p.GetIndexParameters().Length > 0) continue;
                if (p.Name.StartsWith("_")) continue;
                string v;
                try
                {
                    var raw = p.GetValue(obj);
                    v = raw == null ? "null" : Json.Str(raw.ToString());
                    if (v.Length > 200) v = Json.Str(v.Substring(0, 200));
                }
                catch (Exception e) { v = Json.Str("<err:" + e.GetType().Name + ">"); }
                vals.Add(Json.Str(p.Name) + ":" + v);
            }
            parts.Add("\"values\":{" + string.Join(",", vals) + "}");
            return "{" + string.Join(",", parts) + "}";
        }

        private static Type Find(string name)
        {
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] types;
                try { types = asm.GetTypes(); } catch { continue; }
                foreach (var t in types)
                {
                    if (t.FullName == name || t.Name == name) return t;
                }
            }
            return null;
        }

        public static string Dump(string name)
        {
            Type found = null;
            foreach (var asm in AppDomain.CurrentDomain.GetAssemblies())
            {
                Type[] types;
                try { types = asm.GetTypes(); } catch { continue; }
                foreach (var t in types)
                {
                    if (t.FullName == name || t.Name == name) { found = t; break; }
                }
                if (found != null) break;
            }
            if (found == null) return "{\"error\":\"type not found\"}";

            var sb = new StringBuilder("{\"type\":").Append(Json.Str(found.FullName ?? found.Name));
            sb.Append(",\"props\":[");
            bool first = true;
            foreach (var p in found.GetProperties())
            {
                if (!first) sb.Append(',');
                first = false;
                sb.Append(Json.Str(p.PropertyType.Name + " " + p.Name));
            }
            sb.Append("],\"methods\":[");
            first = true;
            foreach (var m in found.GetMethods())
            {
                if (m.IsSpecialName) continue;
                if (!first) sb.Append(',');
                first = false;
                var ps = new StringBuilder();
                foreach (var pp in m.GetParameters()) ps.Append(pp.ParameterType.Name).Append(' ').Append(pp.Name).Append(", ");
                sb.Append(Json.Str(m.ReturnType.Name + " " + m.Name + "(" + ps.ToString().TrimEnd(' ', ',') + ")"));
            }
            sb.Append("]}");
            return sb.ToString();
        }
    }
}