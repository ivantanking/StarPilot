import time
import math
import os
import glob
import subprocess
import threading
import requests
import numpy as np
import cv2
import cereal.messaging as messaging
from msgq.visionipc import VisionIpcClient
from cereal.visionipc import VisionStreamType

# ================= 推播與哨兵參數設定 =================
def _read_local_setting(path, default=""):
    """讀取車上本機設定檔 (不在 git repo 內) 的第一行內容。

    安全考量: 本 repo 是公開 fork，任何寫死在程式碼裡的 token
    都會被 2 小時同步推上 GitHub 公開，任何人都能冒用 bot。
    因此 Telegram token 只存放在車上的 /data/tailscale/tg_token.txt
    (chmod 600)，程式啟動時才讀進來；檔案不存在或讀不到時
    回傳 default，讓沒有放 token 的車/分支自動退回 ntfy。
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            value = f.read().strip()
        return value if value else default
    except OSError:
        return default

# [選項 A] ntfy.sh 設定 (免費附件上限 2MB，30 秒雙鏡頭影片會超限被拒)
NTFY_TOPIC = "ivan_es300h_sentry_9988"  # 請確認與你手機 App 訂閱的頻道名稱一致

# [選項 B] Telegram Bot 設定 (附件上限 50MB，可傳原畫質哨兵影片)
# token 只讀車上檔案，絕不寫進 repo；chat id 不是憑證，
# 可放 /data/tailscale/tg_chat_id.txt 覆寫，沒放就用預設值。
TG_BOT_TOKEN = _read_local_setting("/data/tailscale/tg_token.txt", "")
TG_CHAT_ID = _read_local_setting("/data/tailscale/tg_chat_id.txt", "6923820189")

# 推播方式自動選擇: 車上有 token 檔就用 Telegram 傳照片+影片，
# 沒有 token (例如其他車或還沒設定) 就維持原本的 ntfy 行為。
PUSH_METHOD = "telegram" if TG_BOT_TOKEN else "ntfy"

# 靈敏度、雙鏡頭錄影與保護參數
DUAL_CAM_MODE = True                    # True = 前廣角 + 車內雙鏡頭上下拼接; False = 僅前廣角鏡頭
ACCEL_THRESHOLD = 0.20                  # 預設震動靈敏度 (優先同步網頁 sentry_sens.txt 設定)
ARM_DELAY_SECONDS = 30                  # 熄火後延遲幾秒才進入警戒 (過濾下車關門震動)
RECORD_SECONDS = 15                     # 觸發震動後錄影秒數 (建議 10 ~ 20 秒)
COOLDOWN_SECONDS = 60                   # 每次警報冷卻時間 (秒)，避免連續洗版
LOW_VOLTAGE_MV = 11400                  # 預設低電壓保護閾值 (優先同步網頁 low_v.txt 設定)
SNAPSHOT_DIR = "/data/media/0/sentry"   # 觸發時本地備份照片與影片的資料夾
MAX_SAVED_FILES = 60                    # 最多保留幾個舊檔 (自動循環刪除最舊檔案)
# ======================================================

os.makedirs(SNAPSHOT_DIR, exist_ok=True)
custom_sensord_proc = None
is_car_on = False

def get_low_voltage_mv():
    """直接同步三鏡頭監看網頁 (/data/tailscale/low_v.txt) 的低電壓保護設定"""
    vcfg = "/data/tailscale/low_v.txt"
    try:
        if os.path.exists(vcfg):
            val = float(open(vcfg).read().strip())
            if val <= 0:
                return 0
            return int(val * 1000)
    except Exception:
        pass
    return LOW_VOLTAGE_MV

def get_record_seconds():
    """讀取自選錄影秒數 (/data/tailscale/sentry_record.txt)，限制 5~120 秒，預設 15 秒"""
    rcfg = "/data/tailscale/sentry_record.txt"
    try:
        if os.path.exists(rcfg):
            val = int(float(open(rcfg).read().strip()))
            return max(5, min(120, val))
    except Exception:
        pass
    return RECORD_SECONDS

def get_accel_threshold():
    """直接同步三鏡頭監看網頁 (/data/tailscale/sentry_sens.txt) 的震動靈敏度設定"""
    scfg = "/data/tailscale/sentry_sens.txt"
    try:
        if os.path.exists(scfg):
            val = float(open(scfg).read().strip())
            if val <= 0:
                return 0.0
            return val
    except Exception:
        pass
    return ACCEL_THRESHOLD

def cleanup_old_files():
    """自動清理過舊的照片與影片，避免佔滿儲存空間"""
    try:
        files = sorted(glob.glob(os.path.join(SNAPSHOT_DIR, "sentry_*")), key=os.path.getmtime)
        while len(files) > MAX_SAVED_FILES:
            oldest = files.pop(0)
            os.remove(oldest)
    except Exception as e:
        print(f"清理舊檔案失敗: {e}")

def ensure_sensord_running():
    """僅在停車警戒模式下，確保 sensord.py 在背景運行以提供 IMU 震動數據"""
    global custom_sensord_proc
    res = subprocess.run(["pgrep", "-f", "sensord.py"], stdout=subprocess.PIPE)
    if res.returncode != 0:
        sensord_py = "/data/openpilot/openpilot/system/sensord/sensord.py"
        if os.path.exists(sensord_py):
            env = os.environ.copy()
            env["PYTHONPATH"] = "/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/openpilot"
            custom_sensord_proc = subprocess.Popen(
                ["python3", sensord_py],
                env=env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            print("[哨兵系統] 已在停車警戒模式喚醒 sensord.py 讀取 IMU")

def stop_custom_sensord():
    global custom_sensord_proc
    subprocess.run(["pkill", "-9", "-f", "openpilot/system/sensord/sensord.py"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if custom_sensord_proc is not None:
        try:
            custom_sensord_proc.kill()
            custom_sensord_proc.wait(timeout=0.5)
        except Exception:
            pass
        custom_sensord_proc = None
    print("[哨兵系統] 已強制秒殺自啟 sensord.py 並釋放控制權給行車系統")
def is_camerad_running():
    """檢查目前 camerad 影像服務是否正在執行"""
    res = subprocess.run(["pgrep", "-f", "camerad"], stdout=subprocess.PIPE)
    return res.returncode == 0

def nv12_buf_to_bgr(buf):
    """精準依照 buf.uv_offset 解析 Comma 4 NV12 影像，徹底消除頂部綠邊"""
    w, h, stride = buf.width, buf.height, buf.stride
    yuv = np.frombuffer(buf.data, dtype=np.uint8)
    y_plane = yuv[:stride * h].reshape((h, stride))[:, :w]
    uv_offset = getattr(buf, "uv_offset", stride * h)
    uv_plane = yuv[uv_offset : uv_offset + stride * (h // 2)].reshape((h // 2, stride))[:, :w]
    nv12_clean = np.vstack([y_plane, uv_plane])
    return cv2.cvtColor(nv12_clean, cv2.COLOR_YUV2BGR_NV12)

def resize_to_width(bgr, target_w=960):
    """等比例縮放影像至指定寬度，並確保高度為偶數"""
    h, w = bgr.shape[:2]
    target_h = int(h * (target_w / w))
    if target_h % 2 != 0:
        target_h += 1
    return cv2.resize(bgr, (target_w, target_h))

def send_media_alert(title, message, file_path=None, is_video=False, priority="high"):
    """發送文字、照片或影片推播至手機，並檢查 HTTP 狀態碼確認真的送達"""
    resp = None
    try:
        if PUSH_METHOD == "ntfy":
            ntfy_url = "https://ntfy.sh" + "/" + NTFY_TOPIC
            if file_path and os.path.exists(file_path):
                with open(file_path, "rb") as f:
                    resp = requests.put(
                        ntfy_url,
                        data=f,
                        headers={
                            "Title": title.encode("utf-8"),
                            "Message": message.replace("\n", " | ").encode("utf-8"),
                            "Filename": os.path.basename(file_path),
                            "Priority": priority,
                            "Tags": "movie_camera,car" if is_video else "rotating_light,car"
                        },
                        timeout=30
                    )
            else:
                resp = requests.post(
                    ntfy_url,
                    data=message.encode("utf-8"),
                    headers={
                        "Title": title.encode("utf-8"),
                        "Priority": priority,
                        "Tags": "rotating_light,car"
                    },
                    timeout=10
                )

        elif PUSH_METHOD == "telegram":
            if file_path and os.path.exists(file_path):
                endpoint = "sendVideo" if is_video else "sendPhoto"
                field_name = "video" if is_video else "photo"
                url = "https://api.telegram.org" + "/bot" + TG_BOT_TOKEN + "/" + endpoint
                with open(file_path, "rb") as f:
                    resp = requests.post(
                        url,
                        data={"chat_id": TG_CHAT_ID, "caption": f"🚨 {title}\n\n{message}"},
                        files={field_name: f},
                        timeout=60
                    )
            else:
                url = "https://api.telegram.org" + "/bot" + TG_BOT_TOKEN + "/sendMessage"
                resp = requests.post(
                    url,
                    data={"chat_id": TG_CHAT_ID, "text": f"🚨 {title}\n\n{message}"},
                    timeout=10
                )
        # 檢查 HTTP 狀態碼: 4xx/5xx 代表被伺服器拒絕 (例如 ntfy 附件超限、
        # Telegram token/chat id 錯誤)，必須印出失敗原因，不能假裝成功
        if resp is not None and resp.status_code >= 400:
            print(f"推播發送失敗: HTTP {resp.status_code} {resp.text[:200]}")
        else:
            print(f"手機推播發送成功！({'影片' if is_video else '照片/文字'})")
    except Exception as e:
        print(f"推播發送失敗: {e}")

def get_combined_frame(client_wide, client_cabin, target_w=960, last_cabin_img=None):
    """讀取前廣角與車內畫面，並上下拼接成單張畫面"""
    buf_w = client_wide.recv(timeout_ms=150)
    if buf_w is None:
        return None, last_cabin_img

    img_wide = resize_to_width(nv12_buf_to_bgr(buf_w), target_w)

    if not DUAL_CAM_MODE or client_cabin is None:
        return img_wide, None

    buf_c = client_cabin.recv(timeout_ms=50)
    if buf_c is not None:
        last_cabin_img = resize_to_width(nv12_buf_to_bgr(buf_c), target_w)

    if last_cabin_img is not None:
        combined = np.vstack([img_wide, last_cabin_img])
        return combined, last_cabin_img
    return img_wide, None

def get_prerecord_seconds():
    """讀取預錄秒數 (/data/tailscale/sentry_prerecord.txt)：0=關閉省電，5 或 10 秒"""
    pcfg = "/data/tailscale/sentry_prerecord.txt"
    try:
        if os.path.exists(pcfg):
            val = int(float(open(pcfg).read().strip()))
            return val if val in (0, 5, 10) else 0
    except Exception:
        pass
    return 0

# 預錄環形緩衝：list of (時間, JPEG bytes)，由緩衝執行緒維護
pre_buffer = []
pre_buffer_lock = threading.Lock()
pre_thread = None
pre_stop = threading.Event()
pre_camerad_proc = None

def _prerecord_loop():
    """警戒期間持續抓雙鏡畫面存入緩衝；預錄關閉或上車發動時結束並關相機省電"""
    global pre_camerad_proc
    client_wide = client_cabin = None
    last_cabin = None
    try:
        if not is_camerad_running():
            pre_camerad_proc = subprocess.Popen(
                ["/data/openpilot/openpilot/system/camerad/camerad"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            time.sleep(2.5)
        client_wide = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_WIDE_ROAD, True)
        if not client_wide.connect(False):
            return
        if DUAL_CAM_MODE:
            client_cabin = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_CABIN, True)
            if not client_cabin.connect(False):
                client_cabin = None
        while not pre_stop.is_set() and not is_car_on:
            pre_sec = get_prerecord_seconds()
            if pre_sec <= 0:
                break
            frame, last_cabin = get_combined_frame(client_wide, client_cabin, 960, last_cabin)
            if frame is not None:
                ok, jpg = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
                if ok:
                    now_t = time.time()
                    with pre_buffer_lock:
                        pre_buffer.append((now_t, jpg.tobytes()))
                        # 只保留預錄秒數內的畫面，舊的丟掉
                        while pre_buffer and now_t - pre_buffer[0][0] > pre_sec:
                            pre_buffer.pop(0)
            time.sleep(0.08)
    except Exception as e:
        print(f"預錄緩衝錯誤: {e}")
    finally:
        with pre_buffer_lock:
            pre_buffer.clear()
        if pre_camerad_proc is not None:
            pre_camerad_proc.terminate()
            pre_camerad_proc = None

def ensure_prerecord_running():
    """預錄開啟且緩衝執行緒未跑時啟動它"""
    global pre_thread
    if get_prerecord_seconds() > 0 and (pre_thread is None or not pre_thread.is_alive()):
        pre_stop.clear()
        pre_thread = threading.Thread(target=_prerecord_loop, daemon=True)
        pre_thread.start()
        print("[哨兵預錄] 已啟動震動前畫面緩衝")

def capture_photo_and_record_video(delta, voltage_mv):
    """
    1. 瞬間抓拍一張「前廣角 + 車內」雙鏡頭拼接 JPG 並立刻推播
    2. 持續錄製 RECORD_SECONDS 秒雙鏡頭拼接 MP4 影片，錄完後再推播
    """
    temp_proc = None
    video_writer = None
    try:
        # 緩衝 4 秒：若為車主開門上車並隨即發動引擎，直接取消不搶佔相機硬體
        for _ in range(40):
            if is_car_on:
                print("[哨兵取消] 偵測到車主上車發動，取消觸發並禮讓行車攝影機")
                return
            time.sleep(0.1)

        if not is_camerad_running():
            temp_proc = subprocess.Popen(
                ["/data/openpilot/openpilot/system/camerad/camerad"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            time.sleep(2.5)

        client_wide = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_WIDE_ROAD, True)
        if not client_wide.connect(False):
            print("無法連線至前廣角鏡頭 VisionIpcClient")
            return

        client_cabin = None
        if DUAL_CAM_MODE:
            client_cabin = VisionIpcClient("camerad", VisionStreamType.VISION_STREAM_CABIN, True)
            if not client_cabin.connect(False):
                print("車內鏡頭連線失敗，自動降級為單前鏡頭模式")
                client_cabin = None

        target_w = 960
        first_frame = None
        last_cabin = None
        for _ in range(20):
            first_frame, last_cabin = get_combined_frame(client_wide, client_cabin, target_w, last_cabin)
            if first_frame is not None and (client_cabin is None or last_cabin is not None):
                break
            time.sleep(0.05)

        if first_frame is None:
            print("讀取鏡頭影像逾時")
            return

        record_seconds = get_record_seconds()
        timestamp = time.strftime("%Y%m%d_%H%M%S")
        img_path = os.path.join(SNAPSHOT_DIR, f"sentry_{timestamp}.jpg")
        cv2.imwrite(img_path, first_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])

        cam_desc = "前廣角 + 車內雙鏡" if last_cabin is not None else "前廣角單鏡"
        msg_photo = (
            f"偵測到異常車身震動！({cam_desc})\n"
            f"震動強度: {delta:.3f} m/s²\n"
            f"電瓶電壓: {voltage_mv/1000:.2f}V\n"
            f"時間: {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"正在背景錄製 {record_seconds} 秒現場影片..."
        )
        send_media_alert("ES300h 停車哨兵警報", msg_photo, file_path=img_path, is_video=False, priority="urgent")

        out_h, out_w = first_frame.shape[:2]
        if out_h % 2 != 0:
            out_h += 1
            first_frame = cv2.resize(first_frame, (out_w, out_h))

        video_path = os.path.join(SNAPSHOT_DIR, f"sentry_{timestamp}.mp4")
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        fps = 15.0
        video_writer = cv2.VideoWriter(video_path, fourcc, fps, (out_w, out_h))

        # 取出預錄段（震動前畫面），先寫入影片，後段接著錄
        with pre_buffer_lock:
            pre_frames = list(pre_buffer)
            pre_buffer.clear()
        if pre_frames:
            print(f"寫入預錄段 {len(pre_frames)} 幀（震動前畫面）")
            base_t = pre_frames[0][0]
            written = 0
            for ts, jpg in pre_frames:
                img = cv2.imdecode(np.frombuffer(jpg, dtype=np.uint8), cv2.IMREAD_COLOR)
                if img is None:
                    continue
                if img.shape[0] != out_h or img.shape[1] != out_w:
                    img = cv2.resize(img, (out_w, out_h))
                expected = int((ts - base_t) * fps) + 1
                for _ in range(max(1, expected - written)):
                    video_writer.write(img)
                    written += 1
        print(f"開始錄製 {record_seconds} 秒雙鏡頭哨兵影片 ({out_w}x{out_h}): {video_path}")
        start_rec = time.time()
        frame_interval = 1.0 / fps
        last_write = 0
        frames_written = 0

        while time.time() - start_rec < record_seconds and not is_car_on:
            now_t = time.time()
            if now_t - last_write >= frame_interval:
                frame, last_cabin = get_combined_frame(client_wide, client_cabin, target_w, last_cabin)
                if frame is not None:
                    last_write = now_t
                    if frame.shape[0] != out_h or frame.shape[1] != out_w:
                        frame = cv2.resize(frame, (out_w, out_h))
                    # 依經過時間補幀，確保影片長度等於所選秒數
                    expected = int((now_t - start_rec) * fps) + 1
                    for _ in range(max(1, expected - frames_written)):
                        video_writer.write(frame)
                        frames_written += 1
            else:
                time.sleep(0.01)

        video_writer.release()
        video_writer = None
        print("雙鏡頭影片錄製完成，準備推播至手機...")

        msg_video = f"ES300h 現場錄影存證 ({cam_desc} / {record_seconds}秒)\n時間: {time.strftime('%Y-%m-%d %H:%M:%S')}"
        send_media_alert("ES300h 哨兵錄影存證", msg_video, file_path=video_path, is_video=True, priority="high")
        cleanup_old_files()

    except Exception as e:
        print(f"拍照/錄影過程發生錯誤: {e}")
    finally:
        if video_writer is not None:
            video_writer.release()
        if temp_proc is not None:
            temp_proc.terminate()
            try:
                temp_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                temp_proc.kill()

def main():
    global is_car_on
    try:
        os.makedirs("/data/params/d", exist_ok=True)
        with open("/data/params/d/DisablePowerDown", "w") as f:
            f.write("1")
    except Exception as e:
        print(f"設定 DisablePowerDown 失敗: {e}")

    sm = messaging.SubMaster(['accelerometer', 'pandaStates'])

    base_x, base_y, base_z = None, None, None
    last_alert_time = 0
    low_volt_count = 0
    last_ignition_on_time = time.time()
    last_sensord_check = 0
    is_armed = False

    ignition = False
    voltage_mv = 14000
    print(f"啟動 Comma 4 停車哨兵監測（網頁電壓 {get_low_voltage_mv()/1000:.1f}V + 靈敏度 {get_accel_threshold()}）...")

    while True:
        sm.update(100)
        now = time.time()

        if sm.updated['pandaStates'] and len(sm['pandaStates']) > 0:
            ps = sm['pandaStates'][0]
            ignition = bool(ps.ignitionLine or ps.ignitionCan)
            is_car_on = ignition
            voltage_mv = ps.voltage

            if ignition:
                last_ignition_on_time = now
                if is_armed:
                    is_armed = False
                    stop_custom_sensord()
                    print("[哨兵解除] 偵測到車輛啟動，執行系統重啟以釋放硬體與記憶體...", flush=True)
                    subprocess.run(["sudo", "reboot"])

            cutoff_mv = get_low_voltage_mv()
            if not ignition and cutoff_mv > 0 and 8000 < voltage_mv < cutoff_mv:
                low_volt_count += 1
                if low_volt_count >= 300:
                    send_media_alert(
                        "ES300h 電瓶低電壓保護",
                        f"目前電瓶電壓僅 {voltage_mv/1000:.2f}V（低於設定值 {cutoff_mv/1000:.1f}V），為保護油電小電瓶，Comma 4 即將自動關機。",
                        priority="urgent"
                    )
                    time.sleep(3)
                    os.system("sudo shutdown -h now")
                    break
            else:
                low_volt_count = 0

        armed_now = (not ignition) and ((now - last_ignition_on_time) >= ARM_DELAY_SECONDS)
        if armed_now and not is_armed:
            is_armed = True
            print(f"[哨兵啟動] 已熄火滿 {ARM_DELAY_SECONDS} 秒，正式進入停車震動警戒！")

        if is_armed and (now - last_sensord_check > 5.0):
            last_sensord_check = now
            ensure_sensord_running()
            ensure_prerecord_running()

        if sm.updated['accelerometer']:
            acc = sm['accelerometer'].acceleration.v
            if len(acc) == 3:
                x, y, z = acc[0], acc[1], acc[2]

                if base_x is None:
                    base_x, base_y, base_z = x, y, z
                else:
                    base_x = base_x * 0.98 + x * 0.02
                    base_y = base_y * 0.98 + y * 0.02
                    base_z = base_z * 0.98 + z * 0.02

                delta = math.sqrt((x - base_x)**2 + (y - base_y)**2 + (z - base_z)**2)

                thresh = get_accel_threshold()
                if is_armed and thresh > 0 and delta > thresh:
                    if now - last_alert_time > COOLDOWN_SECONDS:
                        last_alert_time = now
                        print(f"[警報觸發] 震動強度: {delta:.3f} m/s² (門檻 {thresh})")
                        threading.Thread(
                            target=capture_photo_and_record_video,
                            args=(delta, voltage_mv),
                            daemon=True
                        ).start()

if __name__ == "__main__":
    main()
