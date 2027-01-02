import time
import math
import os
import glob
import subprocess
import signal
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

class SentryVideoWriter:
    """
    哨兵影片寫入器：優先用 ffmpeg libx264 編碼 H.264，失敗時退回 cv2 mp4v。

    為什麼不用 cv2.VideoWriter 直接寫 H.264：
    車上 OpenCV 的 avc1/H264 走 h264_v4l2m2m 硬體編碼器，實測找不到裝置、
    開不起來；cv2 唯一能寫的 mp4v 雖然錄得出來，但 iPhone 版 Telegram
    解不了 mp4v，影片傳到手機只會顯示靜止的第一幀（存到相簿才播得動）。
    車上 ffmpeg 有 libx264 軟體編碼，且已實測可用 pipe:0 餵 rawvideo
    幀進去編 H.264，產出的影片 Telegram 可直接播放。

    注意車上 ffmpeg 是精簡版：輸入只能用 pipe:0，不能用 "-"；
    協定只支援 file 與 pipe。所以指令形狀固定如下，不要改成 "-i -"。

    備援策略：ffmpeg 起不來、啟動後立刻結束、或錄影中 pipe 斷掉
    (BrokenPipeError 等)，就切換成 cv2 mp4v VideoWriter 繼續錄，
    確保警報影片不會整支遺失。mp4v 在 Telegram 上播不動，但本地檔案
    完整、存到相簿可播放，總比沒錄到好。錄影中途才斷 pipe 時，
    mp4v 會覆寫同一個檔案路徑，斷掉之前那段畫面會遺失，
    但斷掉之後的畫面會完整保留下來。
    """

    def __init__(self, video_path, fps, out_w, out_h):
        # 保存輸出路徑與影像規格，備援切換 mp4v 時還要用到同一組參數
        self.video_path = video_path
        self.fps = fps
        self.out_w = out_w
        self.out_h = out_h
        self.proc = None        # ffmpeg 子程序，None 代表目前沒在用 ffmpeg
        self.cv_writer = None   # cv2 mp4v 備援寫入器，None 代表還沒切換
        self.released = False   # 防止 release() 被重複呼叫（正常結束與 finally 都會呼叫）
        try:
            # 組 ffmpeg 指令：從 pipe:0 讀 BGR rawvideo 原始幀，
            # 用 libx264 編成 H.264，yuv420p 是手機/Telegram 相容性最好的像素格式，
            # +faststart 把 moov 索引移到檔頭，Telegram 才能邊下載邊播。
            # preset veryfast 是在 comma 的 CPU 上兼顧編碼速度與畫質的選擇，
            # 太慢的 preset 會讓 pipe 塞住、錄影迴圈被 write 擋住而掉幀。
            cmd = [
                "ffmpeg", "-v", "error", "-y",
                "-f", "rawvideo", "-pix_fmt", "bgr24",
                "-s", f"{out_w}x{out_h}", "-r", str(fps),
                "-i", "pipe:0",
                "-an",  # 哨兵影片沒有音訊，明確停用音訊串流
                "-c:v", "libx264", "-preset", "veryfast",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                video_path,
            ]
            self.proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # Popen 成功只代表程序有啟動，不代表 ffmpeg 沒立刻出錯結束
            # （例如 libx264 不存在）。等一小段時間檢查它還活著，
            # 死了就立刻切 mp4v，不要等到第一幀寫入才發現。
            time.sleep(0.1)
            if self.proc.poll() is not None:
                raise RuntimeError(f"ffmpeg 啟動後立刻結束，exit code={self.proc.returncode}")
            print("[哨兵錄影] 使用 ffmpeg libx264 編碼 H.264")
        except Exception as e:
            # ffmpeg 找不到、啟動失敗或立刻結束，都退回 mp4v 保底
            print(f"[哨兵錄影] ffmpeg H.264 啟動失敗，退回 cv2 mp4v: {e}")
            self.proc = None
            self._start_cv_writer()

    def _start_cv_writer(self):
        """開啟 cv2 mp4v 備援寫入器（覆寫同一個輸出路徑）。"""
        fourcc = cv2.VideoWriter_fourcc(*'mp4v')
        self.cv_writer = cv2.VideoWriter(
            self.video_path, fourcc, self.fps, (self.out_w, self.out_h)
        )

    def _fallback_to_mp4v(self, reason):
        """錄影中 ffmpeg 出問題時，切換到 mp4v 繼續錄剩下的畫面。"""
        print(f"[哨兵錄影] ffmpeg pipe 中斷，退回 cv2 mp4v 繼續錄影: {reason}")
        # 先收掉壞掉的 ffmpeg 程序，避免殭屍程序佔著檔案
        if self.proc is not None:
            try:
                self.proc.kill()
                self.proc.wait(timeout=2)
            except Exception:
                pass
            self.proc = None
        if self.cv_writer is None:
            self._start_cv_writer()

    def write(self, frame):
        """寫入一幀 BGR 影像。介面與 cv2.VideoWriter.write 相同。"""
        if self.released:
            return
        # 保險：尺寸不對先 resize，避免 rawvideo 幀大小不一致讓 ffmpeg 解錯位
        if frame.shape[0] != self.out_h or frame.shape[1] != self.out_w:
            frame = cv2.resize(frame, (self.out_w, self.out_h))
        if self.proc is not None:
            try:
                # rawvideo 沒有檔頭，每幀就是 out_w*out_h*3 bytes 的 BGR 資料，
                # 必須是連續記憶體的 uint8 陣列，tobytes() 才能直接餵進 pipe
                self.proc.stdin.write(
                    np.ascontiguousarray(frame, dtype=np.uint8).tobytes()
                )
                return
            except (BrokenPipeError, OSError, ValueError) as e:
                # pipe 斷掉（ffmpeg 中途死掉）：切 mp4v，並把這一幀補寫進去
                self._fallback_to_mp4v(e)
        if self.cv_writer is not None:
            self.cv_writer.write(frame)

    def release(self):
        """結束錄影：關 pipe 讓 ffmpeg 收尾寫 moov，或釋放 cv2 寫入器。"""
        if self.released:
            return
        self.released = True
        if self.proc is not None:
            try:
                # 關閉 stdin 等於通知 ffmpeg 沒有更多幀了，
                # 它會把剩下的編碼做完並寫入 moov 索引（faststart 移到檔頭）
                self.proc.stdin.close()
            except (BrokenPipeError, OSError, ValueError):
                pass
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                # ffmpeg 卡住不結束就強制砍掉，避免哨兵執行緒被拖死；
                # 這種情況下檔案可能不完整，但不能讓警報流程整個停擺
                print("[哨兵錄影] ffmpeg 收尾逾時，強制結束")
                self.proc.kill()
                try:
                    self.proc.wait(timeout=2)
                except Exception:
                    pass
            self.proc = None
        if self.cv_writer is not None:
            self.cv_writer.release()
            self.cv_writer = None


def get_audio_enabled():
    """讀取哨兵錄音開關 (/data/tailscale/sentry_audio.txt)：檔案內容為 0 時關閉，其餘（含檔案不存在）預設開啟。"""
    return _read_local_setting("/data/tailscale/sentry_audio.txt", "1") != "0"


class SentryAudioRecorder:
    """
    哨兵麥克風錄音器：用 arecord 錄 comma 4 內建麥克風，錄完再混進影片。

    2027-01-01 車上實測：ALSA 錄音裝置是 card 0 device 0
    (sdm845-tavil-snd-card, MultiMedia1)，arecord -D hw:0,0
    -f S16_LE -r 16000 -c 1 錄 3 秒，峰值 11591（滿格 32767），
    麥克風有聲音進來，不需要另外調 mixer 路由。

    為什麼不直接把音訊餵給編碼影片的那支 ffmpeg：車上 ffmpeg 是
    精簡版，協定只有 file 與 pipe，pipe:0 已被 rawvideo 佔用；
    而且預錄段（震動前畫面）沒有對應的預錄聲音，音訊只能從觸發
    後開始錄。所以做法是 arecord 先錄成 wav 暫存檔，影片錄完後
    再用第二支 ffmpeg 把音訊延遲「預錄段長度」後混進 mp4，
    聲畫才會對齊。任何一步失敗就保留原本的無聲影片，
    警報推播不中斷。
    """

    def __init__(self, wav_path):
        self.wav_path = wav_path
        self.proc = None

    def start(self):
        """啟動 arecord 背景錄音；啟動失敗回傳 False，哨兵照常錄無聲影片。"""
        try:
            self.proc = subprocess.Popen(
                ["arecord", "-D", "hw:0,0", "-f", "S16_LE",
                 "-r", "16000", "-c", "1", "-t", "raw", self.wav_path],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            # 跟影片寫入器一樣，Popen 成功不代表 arecord 沒立刻出錯
            # （例如裝置被佔用），等一下確認它還活著
            time.sleep(0.1)
            if self.proc.poll() is not None:
                print(f"[哨兵錄音] arecord 啟動後立刻結束，exit code={self.proc.returncode}，本次影片無聲")
                self.proc = None
                return False
            print("[哨兵錄音] 麥克風錄音已啟動 (hw:0,0, 16kHz 單聲道)")
            return True
        except Exception as e:
            print(f"[哨兵錄音] arecord 啟動失敗，本次影片無聲: {e}")
            self.proc = None
            return False

    def stop(self):
        """停止錄音並回傳 wav 路徑；沒錄成回傳 None。"""
        if self.proc is None:
            return None
        try:
            # arecord 收到 SIGINT 會正常收尾、把 wav 檔頭的長度寫正確；
            # 直接 kill 會留下檔頭長度為 0 的 wav，ffmpeg 可能讀不到
            self.proc.send_signal(signal.SIGINT)
            self.proc.wait(timeout=3)
        except Exception:
            try:
                self.proc.kill()
                self.proc.wait(timeout=2)
            except Exception:
                pass
        self.proc = None
        # 檔太小代表幾乎沒錄到（只有 44 bytes 檔頭），當作沒錄成
        try:
            if os.path.getsize(self.wav_path) > 4096:
                return self.wav_path
        except OSError:
            pass
        return None


def mux_audio_into_video(video_path, wav_path, delay_seconds):
    """
    把 wav 音訊混進已錄好的 mp4（影像直接 copy 不重編，音訊編 AAC）。

    delay_seconds 是預錄段長度：影片開頭那幾秒是震動前畫面，
    沒有對應聲音，所以音訊要往後延這麼多秒才跟畫面對齊。
    成功就用有聲版覆蓋原影片並回傳 True；失敗保留原無聲影片回傳 False。
    """
    tmp_path = video_path + ".audio.mp4"
    try:
        # 用 -itsoffset 把音訊時間軸往後延，不用 adelay 濾鏡：
        # 車上 ffmpeg 是精簡版，濾鏡不一定齊全，itsoffset 是核心功能最保險
        cmd = [
            "ffmpeg", "-v", "error", "-y",
            "-i", video_path,
            "-itsoffset", f"{max(0.0, delay_seconds):.3f}",
            "-f", "s16le", "-ar", "16000", "-ac", "1",  # raw PCM，車上 ffmpeg 無 wav demuxer
            "-i", wav_path,
            "-map", "0:v", "-map", "1:a",
            "-c:v", "copy",          # 影像不重編，速度快也不掉畫質
            "-c:a", "aac", "-b:a", "64k",
            "-movflags", "+faststart",
            tmp_path,
        ]
        _r = subprocess.run(cmd, timeout=60, stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        if _r.returncode != 0:
            raise RuntimeError(f"ffmpeg exit {_r.returncode}: {_r.stderr.strip()[-300:]}")
        if os.path.getsize(tmp_path) <= 0:
            raise RuntimeError("混音輸出檔案是空的")
        os.replace(tmp_path, video_path)
        print(f"[哨兵錄音] 音訊已混入影片（延遲 {delay_seconds:.1f} 秒對齊預錄段）")
        return True
    except Exception as e:
        print(f"[哨兵錄音] 混音失敗，保留無聲影片: {e}")
        try:
            os.remove(tmp_path)
        except OSError:
            pass
        return False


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
        # H.264 的 yuv420p 要求寬高都是偶數，奇數就各加 1 再 resize，
        # 後面每一幀都會被 resize 成 (out_w, out_h)，規格保持一致
        if out_h % 2 != 0:
            out_h += 1
        if out_w % 2 != 0:
            out_w += 1
        if first_frame.shape[0] != out_h or first_frame.shape[1] != out_w:
            first_frame = cv2.resize(first_frame, (out_w, out_h))

        video_path = os.path.join(SNAPSHOT_DIR, f"sentry_{timestamp}.mp4")
        fps = 15.0
        # 用 SentryVideoWriter 取代原本的 cv2 mp4v：優先 ffmpeg libx264
        # 編 H.264（Telegram 可直接播放），ffmpeg 出問題自動退回 mp4v 保底。
        # write()/release() 介面與 cv2.VideoWriter 相同，下面的預錄段寫入、
        # 補幀邏輯與 finally 釋放都不用改。
        video_writer = SentryVideoWriter(video_path, fps, out_w, out_h)

        # 取出預錄段（震動前畫面），先寫入影片，後段接著錄
        pre_written = 0  # 預錄段實際寫入幀數，之後音訊延遲對齊要用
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
        if pre_frames:
            pre_written = written
        print(f"開始錄製 {record_seconds} 秒雙鏡頭哨兵影片 ({out_w}x{out_h}): {video_path}")
        # 麥克風從即時錄影開始錄（預錄段沒有聲音，混音時再延遲對齊）；
        # 開關關閉或 arecord 起不來就錄無聲影片，流程照常
        audio_recorder = None
        if get_audio_enabled():
            audio_recorder = SentryAudioRecorder(
                os.path.join(SNAPSHOT_DIR, f"sentry_{timestamp}.wav"))
            if not audio_recorder.start():
                audio_recorder = None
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
        # 停錄音並把音訊混進影片；失敗就推原本的無聲版，不擋警報
        if audio_recorder is not None:
            wav_path = audio_recorder.stop()
            if wav_path is not None:
                mux_audio_into_video(video_path, wav_path, pre_written / fps)
                try:
                    os.remove(wav_path)
                except OSError:
                    pass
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
