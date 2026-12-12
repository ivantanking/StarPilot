import glob
import os
import re

# 1. 注入 Tailscale、三鏡頭監控與停車哨兵模式開機自動啟動掛鉤
hook = (
    "(pgrep -x tailscaled >/dev/null || sudo nohup /data/tailscale/tailscaled --state=/data/tailscale/tailscaled.state --socket=/data/tailscale/tailscaled.sock >/dev/null 2>&1 &) && "
    "(pgrep -f custom/cam_stream.py >/dev/null || nohup python3 -u /data/openpilot/custom/cam_stream.py >/tmp/cam_stream.log 2>&1 &) && "
    "(pgrep -f custom/sentry_monitor.py >/dev/null || PYTHONPATH=/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/openpilot:/data/openpilot/opendbc_repo nohup python3 -u /data/openpilot/custom/sentry_monitor.py >/tmp/sentry.log 2>&1 &)"
)
for target in ["launch_chffrplus.sh", "launch_openpilot.sh"]:
  for p in glob.glob(f"**/{target}", recursive=True):
    txt = open(p).read()
    if "custom/sentry_monitor.py" not in txt:
      lines = txt.splitlines()
      # 若先前已注入舊版 hook (僅含 cam_stream.py)，先移除舊行再寫入完整新版 hook
      lines = [line for line in lines if "custom/cam_stream.py" not in line]
      lines.insert(1, hook)
      open(p, "w").write("\n".join(lines) + "\n")
      print("Injected hook into:", p)

# 2. 放寬新版 Comma 4 / StarPilot 駕駛監控 (DM) 超時時間為 580s / 590s / 600s
for fp in glob.glob("**/monitoring/policy.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt
  for prefix in ("_VISION_POLICY_ALERT", "_WHEELTOUCH_POLICY_ALERT"):
    new_txt = re.sub(
        rf"({prefix}_1_TIMEOUT\s*=\s*)[\d.]+", r"\g<1>580.", new_txt
    )
    new_txt = re.sub(
        rf"({prefix}_2_TIMEOUT\s*=\s*)[\d.]+", r"\g<1>590.", new_txt
    )
    new_txt = re.sub(
        rf"({prefix}_3_TIMEOUT\s*=\s*)[\d.]+", r"\g<1>600.", new_txt
    )
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched DM policy:", fp)

# 3. 放寬視覺與姿態丟幀容錯 (vipc_dropped_frames < 3)
for fp in glob.glob("**/modeld/modeld.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace(
      "vipc_dropped_frames == 0", "vipc_dropped_frames < 3"
  )
  # 5. 順便調高 Chestnut eGPU 功耗上限為 130W（若需要 175W 可自行改數字）
  new_txt = new_txt.replace(
      "os.environ.setdefault('AM_POWER_LIMIT', '100')",
      "os.environ.setdefault('AM_POWER_LIMIT', '130')",
  )
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched modeld drop tolerance & AM_POWER_LIMIT:", fp)

for fp in glob.glob("**/modeld/fill_model_msg.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace("vipc_dropped_frames < 1", "vipc_dropped_frames < 3")
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched pose drop tolerance:", fp)

# 4. 掛載 Galaxy 專屬繁體中文擴充字典 (zh-CHT)
for fp in glob.glob("**/galaxy/localization.py", recursive=True):
  txt = open(fp).read()
  target_line = (
      "  return {source: translated for source, translated in messages.items()"
      " if translated and source != translated}"
  )
  replacement = """  result = {source: translated for source, translated in messages.items() if translated and source != translated}
  if code == "zh-CHT":
    try:
      import sys
      if "/data/openpilot" not in sys.path:
        sys.path.insert(0, "/data/openpilot")
      from custom.galaxy_zh_cht import EXTRA_ZH_CHT
      result.update(EXTRA_ZH_CHT)
    except Exception:
      pass
  return result"""
  if target_line in txt and "EXTRA_ZH_CHT" not in txt:
    open(fp, "w").write(txt.replace(target_line, replacement))
    print("Patched Galaxy localization:", fp)
