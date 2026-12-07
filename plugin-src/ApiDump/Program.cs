using System.Reflection;

class Program
{
    static MetadataLoadContext? _mlc;

    static void Main(string[] args)
    {
        // 游戏目录：环境变量 LIMBUS_GAME_DIR，或命令行第一个参数 --game <dir>
        var gameDir = Environment.GetEnvironmentVariable("LIMBUS_GAME_DIR");
        var gi = Array.IndexOf(args, "--game");
        if (gi >= 0 && args.Length > gi + 1) gameDir = args[gi + 1];
        if (string.IsNullOrWhiteSpace(gameDir))
        {
            Console.Error.WriteLine("需要游戏目录：设置 LIMBUS_GAME_DIR 环境变量，或传 --game <dir>");
            return;
        }
        var interop = Path.Combine(gameDir, "BepInEx", "interop");
        var core = Path.Combine(gameDir, "BepInEx", "core");
        var runtime = @"C:\Program Files\dotnet\shared\Microsoft.NETCore.App\6.0.36";

        var paths = new List<string>();
        foreach (var d in new[] { interop, core, runtime })
            if (Directory.Exists(d)) paths.AddRange(Directory.GetFiles(d, "*.dll"));

        _mlc = new MetadataLoadContext(new PathAssemblyResolver(paths.Distinct()));
        var asmPath = Path.Combine(interop, "Assembly-CSharp.dll");
        var ai = Array.IndexOf(args, "--asm");
        if (ai >= 0 && args.Length > ai + 1)
        {
            asmPath = args[ai + 1];
            args = args.Where((x, i) => i != ai && i != ai + 1).ToArray();
        }
        var asm = _mlc.LoadFromAssemblyPath(asmPath);

        var names = asm.GetTypes().Select(t => t.FullName).Where(n => n != null).Cast<string>().OrderBy(x => x).ToList();

        if (args.Length == 0) { Console.WriteLine("types: " + names.Count); return; }

        var mode = args[0];
        if (mode == "--find")
        {
            foreach (var pat in args.Skip(1))
            {
                var hits = names.Where(n => n.Contains(pat)).Take(40).ToList();
                Console.WriteLine("=== " + pat + " (" + hits.Count + ")");
                foreach (var h in hits) Console.WriteLine("   " + h);
            }
            return;
        }
        if (mode == "--type")
        {
            foreach (var name in args.Skip(1)) DumpType(asm, name);
            return;
        }
        foreach (var pat in args)
        {
            var hits = names.Where(n => n.Contains(pat)).Take(30).ToList();
            Console.WriteLine("=== " + pat);
            foreach (var h in hits) Console.WriteLine("   " + h);
        }
    }

    static void DumpType(Assembly asm, string name)
    {
        var t = asm.GetTypes().FirstOrDefault(x => x.FullName == name || x.Name == name);
        if (t == null) { Console.WriteLine("!! not found: " + name); return; }
        Console.WriteLine("=================================================");
        Console.WriteLine("TYPE " + t.FullName + " : " + t.BaseType?.Name);
        foreach (var p in t.GetProperties(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly))
            Console.WriteLine("  PROP  " + Shorten(p.PropertyType) + " " + p.Name);
        foreach (var f in t.GetFields(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly))
            Console.WriteLine("  FIELD " + Shorten(f.FieldType) + " " + f.Name);
        foreach (var m in t.GetMethods(BindingFlags.Public | BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly))
        {
            if (m.IsSpecialName) continue;
            var ps = string.Join(", ", m.GetParameters().Select(x => Shorten(x.ParameterType) + " " + x.Name));
            Console.WriteLine("  METH  " + Shorten(m.ReturnType) + " " + m.Name + "(" + ps + ")");
        }
    }

    static string Shorten(Type t)
    {
        if (t == null) return "?";
        var n = t.Name;
        if (t.IsGenericType)
        {
            var i = n.IndexOf('`');
            return n;
        }
        return n;
    }
}
