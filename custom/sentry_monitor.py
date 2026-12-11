import time
import math
import os
import subprocess
import threading
import requests
import numpy as np
import cv2
import cereal.messaging as messaging
from msgq.visionipc import VisionIpcClient
from cereal.visionipc import VisionStreamType

# ================= 推播與哨兵參數設定 =================
PUSH_METHOD = "ntfy"                    # 選擇推播方式: "ntfy" 或 "telegram"

# [選項 A] ntfy.sh 設定 (推薦：免申請 API，手機裝 ntfy App 訂閱即可)
NTFY_TOPIC = "ivan_es300h_sentry_9988"  # 請確認與你手機 App 訂閱的頻道名稱一致

# [選項 B] Telegram Bot 設定 (若 PUSH_METHOD 設為 "telegram" 時使用)
TG_BOT_TOKEN = "你的_BOT_TOKEN"
TG_CHAT_ID = "你的_CHAT_ID"

# 靈敏度與保護參數
ACCEL_THRESHOLD = 0.20                  # 震動靈敏度閾值 (m/s^2)，越小越靈敏
ARM_DELAY_SECONDS = 30                  # 熄火後延遲幾秒才進入警戒 (過濾下車關門震動)
COOLDOWN_SECONDS = 60                   # 每次警報冷卻時間 (秒)，避免連續洗版
LOW_VOLTAGE_MV = 12000                  # 低電壓關機保護閾值 (12.0V = 12000mV)
SNAPSHOT_DIR = "/data/media/0/sentry"   # 觸發時本地備份照片的資料夾
# ======================================================

os.makedirs(SNAPSHOT_DIR, exist_ok=True)

def ensure_sensord_running():
    """確保 Offroad 休眠狀態下 sensord.py 依然在背景運行以提供 IMU 震動數據"""
    res = subprocess.run(["pgrep", "-f", "sensord.py"], stdout=subprocess.PIPE)
    if res.returncode != 0:
        sensord_py = "/data/openpilot/openpilot/system/sensord/sensord.py"
        if os.path.exists(sensord_py):
            env = os.environ.copy()
            env["PYTHONPATH"] = "/data/openpilot:/data/openpilot/msgq_repo:/data/openpilot/openpilot"
            subprocess.Popen(["python3", sensord_py], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print("[哨兵系統] 已自動喚醒 sensord.py 讀取 IMU 感測器")

def is_camerad_running():
    """檢查目前 camerad 影像服務是否正在執行"""
    res = subprocess.run(["pgrep", "-f", "camerad"], stdout=subprocess.PIPE)
    return res.returncode == 0

def capture_camera_frame(stream_type=VisionStreamType.VISION_STREAM_WIDE_ROAD):
    """截取 Comma 4 前向廣角鏡頭畫面並儲存為 JPG"""
    temp_proc = None
    try:
        if not is_camerad_running():
            temp_proc = subprocess.Popen(
                ["/data/openpilot/openpilot/system/camerad/camerad"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL
            )
            time.sleep(2.5)

        client = VisionIpcClient("camerad", stream_type, True)
        if not client.connect(False):
            print("無法連線至 VisionIpcClient")
            return None

        buf = None
        for _ in range(10):
            buf = client.recv(timeout_ms=200)
            if buf is not None:
                break

        if buf is None:
            print("讀取鏡頭影像逾時")
            return None

        w, h = buf.width, buf.height
        stride = buf.stride
        yuv = np.frombuffer(buf.data, dtype=np.uint8)
        yuv_reshaped = yuv[:stride * h * 3 // 2].reshape((h * 3 // 2, stride))
        yuv_cropped = yuv_reshaped[:, :w]
        bgr = cv2.cvtColor(yuv_cropped, cv2.COLOR_YUV2BGR_NV12)

        timestamp = time.strftime("%Y%m%d_%H%M%S")
        img_path = os.path.join(SNAPSHOT_DIR, f"sentry_{timestamp}.jpg")
        cv2.imwrite(img_path, bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
        return img_path

    except Exception as e:
        print(f"截圖發生錯誤: {e}")
        return None
    finally:
        if temp_proc is not None:
            temp_proc.terminate()
            try:
                temp_proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                temp_proc.kill()

def send_alert_with_photo(title, message, img_path=None, priority="high"):
    """發送文字與照片推播至手機"""
    try:
        if PUSH_METHOD == "ntfy":
            ntfy_url = "https://ntfy.sh" + "/" + NTFY_TOPIC
            if img_path and os.path.exists(img_path):
                with open(img_path, "rb") as f:
                    requests.put(
                        ntfy_url,
                        data=f,
                        headers={
                            "Title": title.encode("utf-8"),
                            "Message": message.replace("\n", " | ").encode("utf-8"),
                            "Filename": os.path.basename(img_path),
                            "Priority": priority,
                            "Tags": "rotating_light,car"
                        },
                        timeout=15
                    )
            else:
                requests.post(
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
            if img_path and os.path.exists(img_path):
                url = "https://telegram.org" + "/bot" + TG_BOT_TOKEN + "/sendPhoto"
                with open(img_path, "rb") as f:
                    requests.post(
                        url,
                        data={"chat_id": TG_CHAT_ID, "caption": f"🚨 {title}\n\n{message}"},
                        files={"photo": f},
                        timeout=15
                    )
            else:
                url = "https://telegram.org" + "/bot" + TG_BOT_TOKEN + "/sendMessage"
                requests.post(
                    url,
                    data={"chat_id": TG_CHAT_ID, "text": f"🚨 {title}\n\n{message}"},
                    timeout=10
                )
        print("手機推播發送成功！")
    except Exception as e:
        print(f"推播發送失敗: {e}")

def handle_vibration_event(delta, voltage_mv):
    """在獨立執行緒中處理拍照與推播"""
    print("正在截取現場畫面...")
    img_path = capture_camera_frame(VisionStreamType.VISION_STREAM_WIDE_ROAD)
    
    msg = (
        f"偵測到異常車身震動！\n"
        f"震動強度: {delta:.3f} m/s²\n"
        f"電瓶電壓: {voltage_mv/1000:.2f}V\n"
        f"時間: {time.strftime('%Y-%m-%d %H:%M:%S')}"
    )
    send_alert_with_photo("ES300h 停車哨兵警報", msg, img_path=img_path, priority="urgent")

def main():
    sm = messaging.SubMaster(['accelerometer', 'pandaStates'])
    
    base_x, base_y, base_z = None, None, None
    last_alert_time = 0
    low_volt_count = 0
    last_ignition_on_time = time.time()  # 記錄最後一次紅火開啟時間（啟動時預設緩衝30秒）
    last_sensord_check = 0
    is_armed = False

    print("啟動 Comma 4 停車哨兵監測（含自動喚醒 IMU、30秒下車緩衝與截圖推播）...")

    while True:
        sm.update(100)
        now = time.time()

        # 每 5 秒檢查一次 sensord.py 是否在運行（防止 Offroad 休眠後 IMU 斷訊）
        if now - last_sensord_check > 5.0:
            last_sensord_check = now
            ensure_sensord_running()

        ignition = False
        voltage_mv = 14000
        if sm.updated['pandaStates'] and len(sm['pandaStates']) > 0:
            ps = sm['pandaStates'][0]
            ignition = ps.ignitionLine
            voltage_mv = ps.voltage

            if ignition:
                last_ignition_on_time = now
                if is_armed:
                    is_armed = False
                    print("[哨兵解除] 偵測到車輛啟動，退出停車警戒模式")

            # 僅在熄火且接車用電瓶 (> 8.0V) 低於 12.0V 時執行關機保護
            if not ignition and 8000 < voltage_mv < LOW_VOLTAGE_MV:
                low_volt_count += 1
                if low_volt_count >= 100:
                    send_alert_with_photo(
                        "ES300h 電瓶低電壓保護",
                        f"目前電瓶電壓僅 {voltage_mv/1000:.2f}V，為保護油電小電瓶，Comma 4 即將自動關機。",
                        priority="urgent"
                    )
                    time.sleep(3)
                    os.system("sudo shutdown -h now")
                    break
            else:
                low_volt_count = 0

        # 判斷是否已熄火超過 ARM_DELAY_SECONDS (30秒)，正式進入警戒
        armed_now = (not ignition) and ((now - last_ignition_on_time) >= ARM_DELAY_SECONDS)
        if armed_now and not is_armed:
            is_armed = True
            print(f"[哨兵啟動] 已熄火滿 {ARM_DELAY_SECONDS} 秒，正式進入停車震動警戒！")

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

                # 僅在「已正式進入警戒 (is_armed == True)」時才觸發警報
                if is_armed and delta > ACCEL_THRESHOLD:
                    if now - last_alert_time > COOLDOWN_SECONDS:
                        last_alert_time = now
                        print(f"[警報觸發] 震動強度: {delta:.3f} m/s²")
                        threading.Thread(
                            target=handle_vibration_event,
                            args=(delta, voltage_mv),
                            daemon=True
                        ).start()

if __name__ == "__main__":
    main()
