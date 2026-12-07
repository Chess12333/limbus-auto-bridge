#!/bin/bash
cd 'C:/Users/13588/Documents/deepseek-harness/default-workspace/limbus-auto-bridge' || exit 1
rm -f _rebuild.sh
git add -A
git -c core.quotepath=false commit -m 'chore(privacy): 移除本机路径与凭据，改用环境变量/占位' 2>&1 | tail -3
cp plugin-src/LimbusAutoBridge/bin/Release/LimbusAutoBridge.dll dist/LimbusAutoBridge.dll
python _pack.py 2>/dev/null || python - <<'PYEOF'
import zipfile, os
dst = r'C:/Users/13588/Documents/deepseek-harness/default-workspace/limbus-auto-bridge'
out = os.path.join(dst, 'dist', 'limbus-auto-bridge-0.1.0.zip')
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for sub in ('bridge','pages','plugin-src','server'):
        for root, dirs, files in os.walk(os.path.join(dst, sub)):
            parts = root.split(os.sep)
            if '__pycache__' in parts or 'bin' in parts or 'obj' in parts: continue
            for f in files:
                p = os.path.join(root, f)
                z.write(p, os.path.relpath(p, dst))
    for f in ('README.md','LICENSE','.gitignore'):
        z.write(os.path.join(dst, f), f)
print('zip size', os.path.getsize(out))
PYEOF
gh release upload v0.1.0 dist/LimbusAutoBridge.dll dist/limbus-auto-bridge-0.1.0.zip --clobber 2>&1 | tail -3
git push -q 2>&1 | tail -2
echo '--- final'
git log --oneline | head -3