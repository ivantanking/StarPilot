import glob
import os
import re

# 1. 注入 Tailscale、三鏡頭監控與停車哨兵模式開機自動啟動掛鉤
hook = (
    "(mkdir -p /data/params/d && echo -n 0 > /data/params/d/StarPortEnabled) && "
    "(pgrep -x tailscaled >/dev/null || sudo nohup /data/tailscale/tailscaled --state=/data/tailscale/tailscaled.state --socket=/data/tailscale/tailscaled.sock >/dev/null 2>&1 &) && "
    "(pgrep -f custom/cam_stream.py >/dev/null || nohup python3 -u /data/openpilot/custom/cam_stream.py >/tmp/cam_stream.log 2>&1 &) && "
    "(pgrep -f custom/sentry_monitor.py >/dev/null || PYTHONPATH=/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/openpilot:/data/openpilot/opendbc_repo nohup python3 -u /data/openpilot/custom/sentry_monitor.py >/tmp/sentry.log 2>&1 &)"
)
for target in ["launch_chffrplus.sh", "launch_openpilot.sh"]:
  for p in glob.glob(f"**/{target}", recursive=True):
    txt = open(p).read()
    if "StarPortEnabled" not in txt or "custom/sentry_monitor.py" not in txt:
      lines = txt.splitlines()
      lines = [
          line
          for line in lines
          if "custom/cam_stream.py" not in line
          and "custom/sentry_monitor.py" not in line
      ]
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

# 3. 放寬視覺與姿態丟幀容錯 (vipc_dropped_frames < 3) 與 Chestnut eGPU 130W
for fp in glob.glob("**/modeld/modeld.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace(
      "vipc_dropped_frames == 0", "vipc_dropped_frames < 3"
  )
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

# 5. 英文介面下強制載入繁體中文字型與完整中文字元集，並強制導航路線語系為繁體中文 (zh-Hant)
for fp in glob.glob("**/system/ui/lib/application.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt
  if '"en": "NotoSansCJKtc-Regular.otf"' not in new_txt:
    new_txt = new_txt.replace(
        '"zh-CHT": "NotoSansCJKtc-Regular.otf",',
        '"zh-CHT": "NotoSansCJKtc-Regular.otf",\n  "en":'
        ' "NotoSansCJKtc-Regular.otf",',
    )
  old_cp = "codepoints = sorted(map(ord, _po_chars(language)))"
  new_cp = (
      'codepoints = sorted(set(map(ord, _po_chars(language))) | (set(map(ord,'
      ' _po_chars("zh-CHT"))) | set(range(0x4E00, 0x9FFF + 1)) if language =='
      ' "en" else set()))'
  )
  if old_cp in new_txt and "0x4E00" not in new_txt:
    new_txt = new_txt.replace(old_cp, new_cp)
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched UI font fallback for Traditional Chinese in English mode:", fp)

for fp in glob.glob("**/selfdrive/navigation/navd.py", recursive=True):
  txt = open(fp).read()
  old_lang = """    lang = self.params.get('LanguageSetting')
    if lang is not None:
      lang = lang.replace('main_', '')"""
  new_lang = "    lang = 'zh-Hant'"
  if old_lang in txt:
    open(fp, "w").write(txt.replace(old_lang, new_lang))
    print("Patched navd.py language to zh-Hant:", fp)

for fp in glob.glob("**/starpilot/ui/presentation.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace(
      '.get(language, "Inter-Regular.ttf")', '.get(language, "unifont.otf")'
  )
  # 新版 BitmapFonts 改用 LANGUAGE_FONTS 對照表加 language_font_file(code)，
  # 英文介面不在表內會退回 Inter，中文路名就變成 ???。
  # NotoSansCJKtc 是只有 449 字的子集字型，路名常用字（街、巷、東、西、北…）
  # 不在裡面，所以 en 與 zh-CHT 都對到完整的 unifont.otf。
  new_txt = new_txt.replace(
      '"zh-CHT": "NotoSansCJKtc-Regular.otf",', '"zh-CHT": "unifont.otf",'
  )
  new_txt = new_txt.replace(
      '"en": "NotoSansCJKtc-Regular.otf",', '"en": "unifont.otf",'
  )
  if '"en": "unifont.otf"' not in new_txt:
    new_txt = new_txt.replace(
        '"zh-CHT": "unifont.otf",',
        '"zh-CHT": "unifont.otf", "en": "unifont.otf",',
    )
    # my-Dom 的 zh-CHT 是 unifont.otf 變體，改掛在 zh-Hant 那一行後面
    if '"en": "unifont.otf"' not in new_txt:
      new_txt = new_txt.replace(
          '"zh-Hant": "unifont.otf",',
          '"zh-Hant": "unifont.otf", "en": "unifont.otf",',
      )
  old_po = (
      'chars.update(TRANSLATIONS_DIR.joinpath(f"app_{language}.po").read_text(encoding="utf-8"))'
  )
  new_po = (
      'po_file = TRANSLATIONS_DIR.joinpath(f"app_{language}.po")\n      if'
      ' po_file.is_file():\n       '
      ' chars.update(po_file.read_text(encoding="utf-8"))'
  )
  if old_po in new_txt:
    new_txt = new_txt.replace(old_po, new_po)
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched StarPilot BitmapFonts fallback to unifont.otf:", fp)

# 6. 導航地址搜尋：Mapbox 查詢帶繁中語言與台灣國家限制，
#    查詢字串自動補「台灣」前綴，台灣門牌地址才搜得到。
for fp in glob.glob("**/starpilot/navigation/owner.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace(
      "{'q': query.strip(), 'access_token': token,",
      "{'q': query.strip() if '台灣' in query else '台灣 ' + query.strip(),"
      " 'access_token': token, 'language': 'zh-Hant', 'country': 'tw',",
  )
  new_txt = new_txt.replace(
      "{'q':query.strip(), 'access_token':current['token'],",
      "{'q':query.strip() if '台灣' in query else '台灣 ' + query.strip(),"
      " 'access_token':current['token'], 'language':'zh-Hant', 'country':'tw',",
  )
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched navigation search for Taiwan addresses:", fp)

# 7. Apple Maps 短連結分享：跟隨 maps.apple/p/ 地點與 maps.apple/r/ 路線短連結，
#    重新導向到 maps.apple.com；回傳連結含 coordinate/address/destination 參數，
#    既有解析器即可取出目的地。路線連結只取 destination，不取 source。
for fp in glob.glob("**/starpilot/navigation/owner.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace(
      r"SHORT_MAP_LINK = re.compile(r'https://(?:maps\.app\.goo\.gl|goo\.gl/maps)/[A-Za-z0-9_-]{1,64}')",
      r"SHORT_MAP_LINK = re.compile(r'https://(?:maps\.app\.goo\.gl|goo\.gl/maps|maps\.apple/[pr])/[A-Za-z0-9_.~-]{1,128}')",
  )
  new_txt = new_txt.replace(
      r"SHORT_MAP_LINK = re.compile(r'https://(?:maps\.app\.goo\.gl|goo\.gl/maps|maps\.apple/p)/[A-Za-z0-9_-]{1,64}')",
      r"SHORT_MAP_LINK = re.compile(r'https://(?:maps\.app\.goo\.gl|goo\.gl/maps|maps\.apple/[pr])/[A-Za-z0-9_.~-]{1,128}')",
  )
  new_txt = new_txt.replace(
      r"GOOGLE_MAP_HOST = re.compile(r'(?:maps\.app\.goo\.gl|goo\.gl|(?:[a-z0-9-]+\.)*google\.com)')",
      r"GOOGLE_MAP_HOST = re.compile(r'(?:maps\.app\.goo\.gl|goo\.gl|(?:[a-z0-9-]+\.)*google\.com|maps\.apple(?:\.com)?)')",
  )
  # Apple 短連結 token 可能含點號（例如 wUD9pN.GUgd56F），舊 patch 版本升級用
  new_txt = new_txt.replace(
      r"SHORT_MAP_LINK = re.compile(r'https://(?:maps\.app\.goo\.gl|goo\.gl/maps|maps\.apple/[pr])/[A-Za-z0-9_~-]{1,128}')",
      r"SHORT_MAP_LINK = re.compile(r'https://(?:maps\.app\.goo\.gl|goo\.gl/maps|maps\.apple/[pr])/[A-Za-z0-9_.~-]{1,128}')",
  )
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched Apple Maps short link sharing:", fp)


# Google 路線轉向指示改繁體中文（上游寫死 en-US）
for fp in glob.glob("**/navigation/google_routes.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace('"languageCode": "en-US"', '"languageCode": "zh-TW"')
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched Google directions language:", fp)


# 導航 ETA / Then 繁中翻譯（zh-CHT 缺這三條）
for fp in glob.glob("**/translations/app_zh-CHT.po", recursive=True):
  txt = open(fp).read()
  if 'msgid "ETA {}"' not in txt:
    txt = txt.rstrip("\n") + "\n\nmsgid \"ETA\"\nmsgstr \"預計到達\"\n\nmsgid \"ETA {}\"\nmsgstr \"預計 {} 到達\"\n\nmsgid \"Then\"\nmsgstr \"接著\"\n"
    open(fp, "w").write(txt)
    print("Patched zh-CHT ETA/Then:", fp)


# 導航畫面 ETA / Then 標籤改中文（上游寫死英文）
for fp in glob.glob("**/starpilot/ui/onroad_navigation.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace("eta = f'ETA {arrival_time", "eta = f'預計 {arrival_time")
  new_txt = new_txt.replace("label = 'Then'", "label = '接著'")
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched navigation ETA/Then labels:", fp)


# 到達時間 AM/PM 改上午/下午
for fp in glob.glob("**/starpilot/ui/onroad_navigation.py", recursive=True):
  txt = open(fp).read()
  new_txt = txt.replace(
      "return arrival.strftime('%I:%M %p').lstrip('0')",
      "return ('下午 ' if arrival.hour >= 12 else '上午 ') + arrival.strftime('%I:%M').lstrip('0')")
  if new_txt != txt:
    open(fp, "w").write(new_txt)
    print("Patched arrival AM/PM:", fp)


# 開啟 u-blox 北斗+Galileo (CFG-GNSS)，關閉 GLONASS；錨點為第一個 UBX-CFG-NAV5 註解
for fp in glob.glob("**/ubloxd/pigeond.py", recursive=True):
  txt = open(fp).read()
  if "CFG-GNSS" not in txt and "      # UBX-CFG-NAV5 (0x06 0x24)\n" in txt:
    gnss_code = """      # UBX-CFG-GNSS (0x06 0x3E): 開啟北斗+Galileo，關閉 GLONASS (客製 patch)
      # 台灣上空北斗衛星多；M8 最多同時 3 個主要系統，故 GPS+北斗+Galileo+QZSS+SBAS。
      # 若模組不接受此設定會回 NACK，send_with_ack 回 False，初始化照常進行、定位維持原樣。
      try:
        _gnss_blocks = [
          (0, 8, 16, 0x010001),  # GPS     enable, L1 C/A
          (1, 1, 3, 0x010001),   # SBAS    enable, L1 C/A
          (2, 4, 8, 0x010001),   # Galileo enable, E1
          (3, 8, 16, 0x010001),  # BeiDou  enable, B1I
          (4, 0, 0, 0x000000),   # IMES    disable
          (5, 0, 3, 0x010001),   # QZSS    enable, L1 C/A
          (6, 0, 0, 0x000000),   # GLONASS disable
        ]
        _payload = bytes([0, 72, 32, len(_gnss_blocks)])
        for _gid, _res, _max, _flags in _gnss_blocks:
          _payload += bytes([_gid, _res, _max]) + _flags.to_bytes(4, "little")
        _msg = b"\\xB5\\x62\\x06\\x3E" + len(_payload).to_bytes(2, "little") + _payload
        pigeon.send_with_ack(add_ubx_checksum(_msg))
        cloudlog.warning("CFG-GNSS sent: GPS+BeiDou+Galileo+QZSS+SBAS")
      except Exception:
        cloudlog.exception("CFG-GNSS failed, keeping default constellations")

"""
    txt = txt.replace("      # UBX-CFG-NAV5 (0x06 0x24)\n", gnss_code + "      # UBX-CFG-NAV5 (0x06 0x24)\n", 1)
    open(fp, "w").write(txt)
    print("Patched pigeond CFG-GNSS:", fp)
