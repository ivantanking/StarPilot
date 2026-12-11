# StarPilot


[![Ask DeepWiki](https://img.shields.io/badge/Ask-DeepWiki-blue?logo=readthedocs&logoColor=white)](https://deepwiki.com/StarPilotHQ/StarPilot)
[![Discord](https://img.shields.io/discord/1387432184121393333?label=Discord)](https://firestar.link/discord)
[![Last Updated](https://img.shields.io/github/last-commit/StarPilotHQ/StarPilot)](https://github.com/StarPilotHQ/StarPilot)
[![Wiki](https://img.shields.io/badge/Wiki-StarPilot-blue?logo=wiki)](https://wiki.firestar.link)
[![App Store](https://img.shields.io/badge/App_Store-black?logo=apple&logoColor=white)](https://firestar.link/ios)
[![Google Play](https://img.shields.io/badge/Google_Play-green?logo=googleplay&logoColor=white)](https://firestar.link/android)

StarPilot is an open source driver assistance system for comma 3, 3X, and 4. This branch is where you can try StarPilot 7.0.

## What's on testing

* **Lane Centering 2.0** can keep the car centered when only one lane line is visible in certain scenarios. When lane markings are unreliable, it falls back to the driving model's path.
* **Enhanced Stops** improves stops at stop signs and traffic lights. Vision Stop Sign Detection uses the road camera to recognize stop signs.
* **Custom Controllers** improve turning behavior on supported vehicles. The Firestar Lateral Method adapts steering to your car, and StarPilot's longitudinal planner manages acceleration and braking on supported radar and vision-only configurations.
* **Custom Models** let you choose from community fine tunes in Galaxy's Model Manager.
* **On-Device UI Replay** lets you review a recorded drive with the driving interface overlaid on the footage.

## StarPort and companion apps

**StarPort** puts the driving display on a compatible Android Auto head unit, with navigation, music controls, and model connection status. Use Mapbox or Google Maps for route guidance, and play audio through compatible car speakers with Spotify Connect or phone audio.

**Galaxy** lets you change settings, download models, update StarPilot, run diagnostics, and manage dashcam footage from your phone. The native apps connect over Wi-Fi, Firestar Link (HTTPS), or Bluetooth. [Download for iOS](https://firestar.link/ios) · [Download for Android](https://firestar.link/android)

## Getting started

Find supported hardware, installation steps, and settings in the [StarPilot wiki](https://wiki.firestar.link). Ask questions in the [community Discord](https://firestar.link/discord) or [open a driving support ticket](https://firestar.link/logs).

## More driving and device features

* Always On Lateral keeps steering assistance available independently of adaptive cruise on supported vehicles.
* Speed Limit Controller uses dashboard, map, or vision data. Curve Speed Controller learns from how you take curves.
* Driving Profiles and Traffic Mode, adjustable alert volume, and vehicle-specific tuning.
* Bluetooth keyboards, controllers, and steering wheel remotes.
* Sentry Mode records motion while parked. V-ASM uses the driver-facing camera to detect vehicles alongside the car.

## GM-only Features

* Increased LKAS fault resiliency
* ASCM_INT and SASCM support
* Custom lateral torque controller, with special tuning for Bolts
* 50% extra torque on 2017 Chevy Bolt
* Improved lateral and longitudinal tuning
* Dashboard cruise control display speed spoofing for vehicles with pedal interceptor
* Extra steering wheel button functionality for vehicles with pedal interceptor
* Optional toggle to boot comma when remote starting your vehicle

## Development

Dependencies are included as ordinary source folders. No recursive submodule checkout is needed. [upstream-sync.json](upstream-sync.json) records the openpilot baseline and the source revisions used for vendored dependencies.

The familiar development entry points are retained:

| Command | Purpose |
| --- | --- |
| `./build` | Build the device software using the matching AGNOS environment |
| `./build --panda` | Build the supported Panda firmware targets |
| `./c3` | Open the comma 3 interface on a development host |
| `./c4` | Open the comma four interface on a development host |
| `./onroad` | Open the onroad development view |
| `./dev` | Use the isolated host development environment |
| `./test` | Run local pre-push regression checks without changing device artifacts |

See the [build guide](docs/how-to/laptop-device-build.md) for setup, prerequisites, and target-specific behavior. The [UI guide](openpilot/starpilot/ui/README.md) describes desktop previews and their limits.

## Testing and vehicle support

StarPilot retains upstream vehicle and Panda safety interfaces and adds regression coverage for its custom behavior. The [safety workflow](.github/workflows/safety.yaml) and feature tests cover distinct parts of the system. A passing interface test, model comparison, or bench run does not establish driving support for every configuration.

Support depends on the vehicle configuration and enabled feature. An existing vehicle identifier or settings page does not by itself establish driving support. Model Laboratory currently exposes management controls, but paired driving inference remains unavailable pending integration and Chestnut validation.

## Integrations and credits

StarPilot builds on [comma.ai's openpilot](https://comma.ai/openpilot), which provides automated lane centering, adaptive cruise control, lane change assist, and driver monitoring.

* **JetLink** is an experimental integration with Zeph Leggett / ZoomPilot's host software. Run a larger driving model on a compatible USB-connected laptop, phone, tablet, or Jetson. See the [JetLink setup and hardware guide](openpilot/starpilot/models/JETLINK.md).
* **Chestnut eGPU** is supported on comma 3, 3X, and 4. The 3 and 3X may need additional GPS setup. The model switcher also supports comma's tinygrad driving models.
* Additional vehicle and hardware integrations include the comma pedal interceptor, Toyota SDSU, ZSS and CAN filter configurations, pre-AP Tesla, Ford, and Polestar 2.

Ford-specific lateral-control and vehicle-support work includes substantial adaptations from
[BluePilot](https://github.com/BluePilotDev/bluepilot/tree/bp-7.0), principally developed by
[Alan Polk](https://github.com/alan-polk) with additional BluePilot contributors. StarPilot's
implementation has since diverged, but that does not erase its lineage. See [CREDITS.md](CREDITS.md)
for the code-level provenance and [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md) for applicable
upstream notices and terms. BluePilot and its contributors do not maintain or endorse StarPilot;
please direct support requests for this adaptation to the StarPilot project.

Hyundai, Kia, and Genesis angle steering and related vehicle support include substantial adaptations
from [sunnypilot](https://github.com/sunnypilot/sunnypilot/tree/hkg-angle-steering-2025) and its
[opendbc angle-steering branch](https://github.com/sunnypilot/opendbc/tree/hkg-angle-steering-2025).
StarPilot's implementation has diverged significantly; the upstream contributors do not maintain
this adaptation. Detailed code lineage is recorded in [CREDITS.md](CREDITS.md).

## Third-Party Notices

* Portions of this software include modified versions of the Material Design Icons provided by Google under the Apache License 2.0. A copy of the license is included in the `LICENSE-MDI` file.
* Ford support includes software adapted from BluePilot's `bp-7.0` branch. The source repository contains both a standard MIT notice and a separate custom SUNNYPILOT LLC notice; StarPilot preserves both in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
* Hyundai, Kia, and Genesis support includes software adapted directly from sunnypilot's HKG angle-steering branch and sunnypilot/opendbc. StarPilot preserves the applicable notices in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

> This project uses software from Haibin Wen and SUNNYPILOT LLC and is licensed under a custom license requiring permission for use.

---

---

## 🚗 2020 Lexus ES300h 專屬客製化功能與維護手冊（Comma 4 / StarPilot）

本分支（`my-Dom` / `my-starpilot`）透過自動化同步工作流（GitHub Actions）與 `custom/apply_patches.py`，在每次同步上游更新時自動整合以下專屬功能與底層調校：

### ✨ 一、 分支專屬客製化項目總覽

1. **全時遠端內網連線（Tailscale Daemon）**
   * 開機即於背景自動啟動 `tailscaled`（掛載 `/data/tailscale/tailscaled.state`），無論車輛停放於何處，只要有行動網路或 Wi-Fi 即可透過虛擬內網隨時 SSH 或開啟網頁監看。
2. **三鏡頭即時網頁監控系統（`custom/cam_stream.py`，Port `8088`）**
   * 支援手機瀏覽器直接連線 `http://<Comma4_Tailscale_IP>:8088`。
   * 提供「標準 / 廣角 / 車內」三鏡頭即時切換、夜視亮度增益（`1.35x`、`1.65x`、`2.0x`）、手動高畫質截圖、即時電瓶電壓顯示、遠端重啟/關機，以及低電壓與哨兵靈敏度即時設定。
3. **全自動雙鏡頭停車哨兵系統（`custom/sentry_monitor.py`）**
   * **30 秒下車防誤報緩衝**：熄火後自動倒數 **30 秒**才進入警戒，過濾自己與乘客開關車門、拿行李的震動。
   * **無衝突 IMU 控制權切換**：僅在進入停車警戒後才喚醒 `sensord.py` 偵測三軸震動；一旦車輛發動，0.1 秒內立刻釋放硬體控制權給行車系統。
   * **雙軌即時推播（ntfy / Telegram）**：
     1. **觸發第 0 秒**：瞬間截取「上方前廣角 ＋ 下方車內」雙鏡頭無綠邊高畫質照片，第一時間推播至手機。
     2. **緊接著 15 秒**：背景持續錄製 **15 秒 MP4 影片**，錄完後自動上傳推播存證。
   * **油電小電瓶低電壓保護**：開機自動寫入 `DisablePowerDown = 1` 停用官方 5 分鐘超時關機；連續 **30 秒**低於網頁設定電壓時，發送緊急警報後自動安全關機（內建 `< 8.0V` 判斷，在家接 5V USB 電源測試不會誤觸發關機）。
4. **駕駛監控（DM）超時放寬**
   * 修改 `monitoring/policy.py`，將視覺與方向盤觸控警告超時時間（`_1_TIMEOUT` / `_2_TIMEOUT` / `_3_TIMEOUT`）放寬至 **`580s` / `590s` / `600s`**，大幅減少長途巡航的頻繁提示干擾。
5. **視覺丟幀容錯與 Chestnut eGPU 效能調校**
   * 修改 `modeld/modeld.py` 與 `modeld/fill_model_msg.py`，將視覺與姿態丟幀容錯放寬至 **`vipc_dropped_frames < 3`**，提升高負載模型推論時的穩定度。
   * 將 Chestnut 外接 eGPU 預設功耗上限（`AM_POWER_LIMIT`）由 `100W` 調升至 **`130W`**，充分釋放大型模型運算效能。
6. **Galaxy Companion App 繁體中文擴充字典（`custom/galaxy_zh_cht.py`）**
   * 透過 `galaxy/localization.py` 自動掛載 `EXTRA_ZH_CHT` 專屬繁體中文翻譯字典，補強 StarPilot 7.0 與 Galaxy App 介面中文化顯示。

---

### 🎛️ 二、 三鏡頭網頁與停車哨兵即時連動設定

透過手機開啟 `http://<Comma4_Tailscale_IP>:8088` 調整下拉選單，設定即時寫入 `/data/tailscale/` 並與哨兵系統無縫同步：

| 網頁控制項目 | 設定檔路徑 | 功能與建議值說明 |
| :--- | :--- | :--- |
| **鏡頭切換 / 截圖** | `/data/media/0/snaps/` | 支援「標準 / 廣角 / 車內」切換、夜視亮度增益與手動高畫質截圖。 |
| **低壓斷電保護** | `/data/tailscale/low_v.txt` | 預設 **`11.4V`**（可選 `11.2V ~ 11.8V` 或 `低壓:關`）。ES300h 過夜停車建議維持 `11.4V` 或 `11.6V`。 |
| **哨兵震動靈敏度** | `/data/tailscale/sentry_sens.txt` | • **哨兵:關 (`0`)**：洗車、保養頂高或自家車庫暫停警報<br>• **極靈敏 (`0.12`)**：室內安靜車庫<br>• **標準 (`0.20`)**：一般戶外車位（預設）<br>• **較低 (`0.30`)**：機械車位或大車頻繁經過處<br>• **最低 (`0.45`)**：強風暴雨或施工旁 |

---

### 📂 三、 本機存檔路徑與自動清理機制

* **哨兵觸發照片與雙鏡影片**：`/data/media/0/sentry/`（檔名格式 `sentry_YYYYMMDD_HHMMSS.jpg / .mp4`）。
* **自動循環空間管理**：目錄內最多自動保留最新 **60 份檔案**（超過自動刪除最舊檔案，不佔滿儲存空間）。
* **系統運行即時日誌**：
  * 哨兵監控日誌：`/tmp/sentry.log`
  * 三鏡頭網頁日誌：`/tmp/cam_stream.log`

---

### 🛠️ 四、 日常維護與常用 SSH 除錯指令

* **查看哨兵與網頁背景是否正常運行**：
  ```bash
  ps aux | grep -E "sentry_monitor|cam_stream"
  cat /tmp/sentry.log
  ```

* **同步 GitHub 最新分支更新（覆蓋本地並套用補丁）**：
  ```bash
  cd /data/openpilot && git fetch origin my-Dom && git reset --hard origin/my-Dom
  ```

* **手動重啟停車哨兵與三鏡頭網頁**：
  ```bash
  pkill -f sentry_monitor.py; pkill -f cam_stream.py
  nohup python3 -u /data/openpilot/custom/cam_stream.py >/tmp/cam_stream.log 2>&1 &
  PYTHONPATH=/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/openpilot nohup python3 -u /data/openpilot/custom/sentry_monitor.py > /tmp/sentry.log 2>&1 &
  ```

* **快速清理所有本機哨兵歷史照片與影片**：
  ```bash
  rm -f /data/media/0/sentry/sentry_*
  ```
