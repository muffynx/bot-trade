# xau-bot — บอทเทรด XAU/USD (MT5 บน Windows / OANDA v20)

บอท Python ตัวเล็ก + Web Dashboard มี 2 กลยุทธ์ให้เลือก (`STRATEGY=ema` / `amd`) และเลือกโบรกได้ 2 แบบ:

| `BROKER` | ใช้กับ | รันที่ |
|---|---|---|
| **`mt5`** (หลัก) | โบรกไหนก็ได้ที่มี MT5 รวม OANDA บัญชีจริงของคนไทย | Windows ที่ติดตั้ง MT5 (คอมตัวเอง / Windows VPS) |
| `oanda` | OANDA v20 API (บัญชี Practice) — OANDA Global Markets (คนไทย) **ไม่มี** v20 สำหรับบัญชีจริง | ที่ไหนก็ได้ รวม Docker / Linux VPS |

> ⚠️ นี่เป็นเครื่องมือ ไม่ใช่การรับประกันกำไร ค่าเริ่มต้นเป็น **DRY_RUN** และไม่ยอมรันบนบัญชีเงินจริงถ้าไม่ตั้ง `ALLOW_LIVE=yes`
> ทดสอบ Backtest กับข้อมูลจริง แล้วรันบนบัญชี Demo ให้นานพอก่อนจะคิดถึงเงินจริง

## กลยุทธ์ที่ 1: `STRATEGY=ema` — EMA + ADX ตามเทรนด์ (H1)
| | |
|---|---|
| เข้า LONG | EMA20 ตัดขึ้น EMA50, ราคาปิด > EMA200, ADX ≥ 20 |
| เข้า SHORT | EMA20 ตัดลง EMA50, ราคาปิด < EMA200, ADX ≥ 20 |
| Stop loss | 2 × ATR(14) — ส่งไปพร้อมออเดอร์ อยู่ฝั่งโบรก (บอทดับก็ยังมี SL) |
| Take profit | 3 × ATR(14) |
| ขนาดไม้ | เสี่ยง `RISK_PCT`% ของ NAV ต่อไม้ (ปัดลงเสมอ) |
| สัญญาณกลับทาง | ปิดไม้เดิม แล้วเปิดตามสัญญาณใหม่ |

ตัดสินใจจากแท่งที่ **ปิดแล้ว** เท่านั้น

## กลยุทธ์ที่ 2: `STRATEGY=amd` — AMD / Power of 3 (M15)
เขียนแนวคิด A-M-D (สะสม → หลอก → ไป) ของสาย ICT/SMC เป็นกฎตายตัวที่ backtest ได้ (เวลาไทย ปรับได้ใน `.env`):

| ขั้น | กฎ |
|---|---|
| **A** สะสม | กรอบ = High/Low ของแท่งช่วง 05:00–14:00 (Asia) · ความกว้างต้องอยู่ระหว่าง 2–15 × ATR |
| **M** หลอก | ช่วง 14:00–23:00 ราคาทะลุขอบกรอบ แต่ไม่เกิน 1.5 × ATR (ไกลกว่านั้น = ทะลุจริง ไม่เทรดฝั่งนั้นทั้งวัน) |
| **D** ไป | แท่งแรกที่ **ปิดกลับเข้ากรอบ** ภายใน 8 แท่ง → เข้าสวนทางที่หลอก |
| (ตัวเลือก) FVG | `AMD_REQUIRE_FVG=true` ต้องเกิด Fair Value Gap ในทางกลับตัวก่อน |
| Stop loss | เลยจุดสุดของตัวหลอก + 0.2 × ATR |
| Take profit | ขอบอีกด้านของกรอบ · ข้ามถ้ากำไรที่คาด < 1 เท่าของความเสี่ยง |
| จำนวน | ไม่เกิน 1 ไม้ต่อวัน |

ทุกการตัดสินใจใช้เฉพาะแท่งที่ปิดแล้ว (มี test ยืนยันว่าไม่แอบดูอนาคต)
ไม่ได้ใส่ส่วนที่ต้องใช้ดุลยพินิจ เช่น "M ไปแตะ OB/FVG สำคัญ" — ถ้าอยากเพิ่ม ต้องนิยามเป็นกฎก่อน
บน Dashboard จะเห็นเส้นกรอบ Asia สีเหลือง และจุดสัญญาณ

**รัน 2 กลยุทธ์พร้อมกัน** = เปิดบอท 2 ชุด ใช้ `DATA_DIR` และ `MT5_MAGIC` คนละค่า (ลิมิตรายวันจะแยกกันต่อชุด)

## ระบบป้องกัน
- `OANDA_ENV=practice` เป็นค่าเริ่มต้น — บัญชี live ต้องตั้ง `ALLOW_LIVE=yes` เพิ่ม ไม่งั้นบอทไม่ยอมรัน
- `DRY_RUN=true` เป็นค่าเริ่มต้น — แค่ log ว่าจะส่งออเดอร์อะไร
- `DAILY_LOSS_PCT` — ขาดทุนถึง % นี้ **จากจุดสูงสุดของวัน** หยุดเปิดไม้ใหม่ทั้งวัน (ตามเวลา `TZ`)
  จุดสูงสุด = ค่าที่มากกว่าระหว่าง NAV ต้นวัน กับ Balance สูงสุดที่ปิดกำไรได้วันนั้น → กำไรที่ปิดแล้วจะไม่ถูกคืนจนหมดก่อนบอทหยุด
- `MAX_LOSSES_PER_DAY` — โดน SL ครบกี่ไม้ หยุดเปิดไม้ใหม่ทั้งวัน (ค่าเริ่ม 2, ใส่ 0 = ปิด)
- **ตัวกรองข่าว** `NEWS_FILTER` — ไม่เปิดไม้ใหม่ 30 นาทีก่อน/หลังข่าว USD ระดับ High (CPI, NFP, FOMC, PPI …)
  ดึงปฏิทินจาก ForexFactory ทุก 6 ชม. เก็บ cache ไว้ใช้ถ้าเน็ตหลุด หรือใช้ไฟล์ CSV ของตัวเอง (`NEWS_FILTER=file`)
  ถ้าโหลดปฏิทินไม่ได้เลย บอทจะ **ไม่บล็อก** แต่ Dashboard จะขึ้นเตือน
- ตัวกรองทั้งหมดหยุดแค่การ **เปิดไม้ใหม่** — ไม้ที่เปิดอยู่ยังมี SL/TP ที่โบรก และสัญญาณกลับทางยังปิดไม้เดิมได้
- **กันรันซ้อน** — ถ้าเปิดบอทตัวที่สองบนโฟลเดอร์ข้อมูลเดียวกัน ตัวที่สองจะไม่ยอมเริ่ม
- `MAX_SPREAD` — Spread กว้างเกิน (เช่น ช่วงข่าว / เปิดตลาด) ไม่เข้า
- **Kill switch** — สร้างไฟล์ `/data/KILL` → ปิดไม้ของ instrument นี้ทั้งหมดและหยุดเปิดใหม่
- Healthcheck ของ Docker เช็ก heartbeat ทุกนาที, log หมุนไฟล์อัตโนมัติ
- Container: read-only root FS, `cap_drop: ALL`, `no-new-privileges`, user ไม่ใช่ root

## ข้อจำกัดที่ควรรู้
- คำนวณขนาดไม้โดยสมมติว่า **บัญชีเป็น USD** (หรือ US cent) — บอทจะไม่ยอมรันถ้าไม่ใช่
- **ไม้ขั้นต่ำ** บอทอ่านจากโบรกทุกครั้ง ถ้าคำนวณได้ต่ำกว่าขั้นต่ำ บอทจะ **ข้าม** ไม่ปัดขึ้นเอง
  สูตร: ทุนขั้นต่ำ ≈ ไม้ขั้นต่ำ (oz) × ระยะ SL ÷ (RISK_PCT/100)
  | ไม้ขั้นต่ำ | เทียบเท่า | ทุนขั้นต่ำ (SL $40, เสี่ยง 0.5%) |
  |---|---|---|
  | 0.01 lot ของสัญญา 100 oz (โบรก MT5 ทั่วไป) | 1 oz | ≈ $8,000 |
  | 0.01 lot ของสัญญา 10 oz | 0.1 oz | ≈ $800 |
  | OANDA v20 | 0.1 oz | ≈ $800 |
  | บัญชี Cent | ≈ 0.01 oz | ≈ $80 |
  เช็กขนาดสัญญาทองของโบรก: MT5 → คลิกขวาที่สัญลักษณ์ใน Market Watch → Specification → Contract size
- ตัวกรองข่าว / ลิมิตรายวัน / จำนวนไม้แพ้ต่อวัน **ไม่ได้จำลองใน Backtest** (ไม่มีปฏิทินข่าวย้อนหลัง)
- Backtest ใช้ไม้ขั้นต่ำ 0.1 oz เป็นค่าเริ่ม ถ้าโบรกของคุณขั้นต่ำ 1 oz ให้ใส่ `--min-units 1`
- **เวลาเซิร์ฟเวอร์ MT5**: AMD อิงเวลา จึงต้องรู้ว่าเวลาโบรกต่างจาก UTC กี่ชั่วโมง บอทหาเองได้ตอนตลาดเปิด
  ถ้ารันหรือดึงข้อมูลตอน **ตลาดปิด (เสาร์–อาทิตย์)** ให้ตั้ง `MT5_SERVER_UTC_OFFSET` เอง
  วิธีหา: เวลาใน Market Watch ของ MT5 ลบ (เวลาไทย − 7) เช่น MT5 แสดง 05:00 ตอนไทย 10:00 → 05 − 03 = **+2**
- Backtest ไม่คิดค่า swap ข้ามคืน และสมมติว่า SL โดนก่อน TP ถ้าโดนทั้งคู่ในแท่งเดียว (เผื่อแย่ไว้ก่อน)

---

## เริ่มใช้งานกับ MT5 บน Windows (แนะนำ)

1. **ติดตั้ง MT5** จากเว็บโบรก แล้วล็อกอินบัญชี **Demo**
2. ใน MT5: กดปุ่ม **Algo Trading** ให้เป็นสีเขียว (ไม่งั้นออเดอร์จะโดนปฏิเสธ retcode 10027)
3. เช็กชื่อสัญลักษณ์ทองใน Market Watch (XAUUSD / XAUUSD.m / GOLD …) และ Contract size
4. ติดตั้ง **Python 3.12** จาก python.org (ติ๊ก "Add python.exe to PATH")
5. ตั้งค่าและรัน:
```powershell
cd G:\Trade\xau-bot
copy .env.example .env       # แก้ BROKER=mt5, MT5_SYMBOL ให้ตรงกับโบรก
powershell -ExecutionPolicy Bypass -File .\run-local.ps1 -Backtest   # ดึงราคาย้อนหลังจาก MT5 + backtest EMA / AMD / AMD+FVG
powershell -ExecutionPolicy Bypass -File .\run-local.ps1             # รันบอท + เปิด Dashboard
```
- ไม่ต้องใส่รหัสผ่านใน `.env` — บอทจะเกาะบัญชีที่ล็อกอินอยู่ใน MT5 แล้ว
- บอทดูแลเฉพาะออเดอร์ที่มีเลข `MT5_MAGIC` ของตัวเอง **ออเดอร์ที่คุณเปิดมือจะไม่ถูกแตะ**
- MT5 ต้องเปิดค้างไว้ ปิด MT5 = บอทต่อไม่ได้ (บอทจะพยายามต่อใหม่เอง)
- ประวัติราคาย้อนหลังได้เท่าที่ MT5 โหลดไว้ — ถ้าได้น้อย เพิ่ม Tools → Options → Charts → Max bars in chart
- Docker ใช้กับ MT5 ไม่ได้ (MT5 เป็นโปรแกรม Windows) ถ้าจะย้ายขึ้นเซิร์ฟเวอร์ ใช้ **Windows VPS** แล้วรันแบบเดียวกัน

---

## ทางเลือก: OANDA v20 + Linux VPS / Docker (BROKER=oanda)

### 1) เอา API token จาก OANDA Practice
เปิดบัญชี Practice (ฟรี) → เข้าเว็บ OANDA → **Manage API Access** → Generate token
จด Account ID (รูปแบบ `101-xxx-xxxxxxxx-xxx`)

### 2) เตรียม VPS (ครั้งเดียว) — Ubuntu 22.04/24.04 หรือ Debian 12
```bash
# บน PC: ส่ง script + public key ขึ้นไป
scp deploy/setup-vps.sh ~/.ssh/id_ed25519.pub root@<vps-ip>:/root/
# บน VPS (root)
bash /root/setup-vps.sh /root/id_ed25519.pub
```
ได้: Docker, user `trader`, ufw (เปิดแค่ SSH), chrony, unattended-upgrades, fail2ban, ปิด SSH password login

### 3) ตั้งค่า
```bash
cp .env.example .env    # แล้วแก้ OANDA_API_TOKEN / OANDA_ACCOUNT_ID
```

### 4) Deploy (จาก PC ใช้ Git Bash / WSL)
```bash
./deploy/deploy.sh trader@<vps-ip> --env .env   # ครั้งแรก
./deploy/deploy.sh trader@<vps-ip>              # อัปเดตโค้ดครั้งต่อไป
```

### 5) Backtest ด้วยข้อมูลจริง (บน VPS)
```bash
cd /opt/xau-bot
docker compose run --rm bot python -m bot.backtest fetch --since 2018-01-01 --out /data/xau_h1.csv
docker compose run --rm bot python -m bot.backtest run --csv /data/xau_h1.csv --nav 10000 --risk 0.5 --spread 0.40
# ลองปรับค่า เช่น
docker compose run --rm bot python -m bot.backtest run --csv /data/xau_h1.csv --adx-min 25 --sl-atr 2.5 --tp-atr 4
# AMD ต้องใช้ข้อมูล M15
docker compose run --rm bot python -m bot.backtest fetch --since 2018-01-01 --granularity M15 --out /data/xau_m15.csv
docker compose run --rm bot python -m bot.backtest run --csv /data/xau_m15.csv --strategy amd --amd-require-fvg true
```
ดูผล **รายปี** เป็นหลัก ระบบที่ดีควรไม่พังหนักในปีที่ทองเป็นขาลง/ไซด์เวย์
อย่าจูนค่าจนผลสวยที่สุด (overfitting) — แบ่งข้อมูลจูนช่วงหนึ่ง แล้วทดสอบอีกช่วงที่ไม่ได้ใช้จูน

---

## รันบนคอม Windows ของตัวเอง

**แบบ A — Docker Desktop** (เฉพาะ BROKER=oanda — เหมือนบน VPS ทุกอย่าง)
```powershell
copy .env.example .env        # แก้ OANDA_API_TOKEN / OANDA_ACCOUNT_ID
docker compose up -d --build
start http://localhost:8080   # Dashboard (ไม่ต้องทำ SSH tunnel)
docker compose logs -f bot
```
ตั้ง Docker Desktop ให้ "Start when you sign in" — container จะกลับมาเองหลังรีสตาร์ท (`restart: unless-stopped`)

**แบบ B — Python ตรงๆ** (ใช้ได้ทั้ง mt5 และ oanda · Python 3.12 จาก python.org)
```powershell
copy .env.example .env
powershell -ExecutionPolicy Bypass -File .\run-local.ps1 -Demo       # ดูหน้า Dashboard ด้วยข้อมูลปลอมก่อน
powershell -ExecutionPolicy Bypass -File .\run-local.ps1 -Backtest   # ดึงราคาทองย้อนหลัง + backtest
powershell -ExecutionPolicy Bypass -File .\run-local.ps1             # รันบอท + เปิด Dashboard
```
ข้อมูลอยู่ในโฟลเดอร์ `data\` ข้างโปรเจกต์ · Kill switch: สร้างไฟล์ `data\KILL`

**ข้อควรระวังเมื่อรันบนคอมตัวเอง** (ปัญหาเดียวกับคลิป "ด็อบบี้")
- ตั้ง Power & sleep → Sleep = **Never** ตอนเสียบปลั๊ก — คอมหลับ = บอทหยุด
- Windows Update: ตั้ง Active hours หรือ Pause updates — กันรีสตาร์ทเอง
- บอทหยุดไม่ทำให้เสียหาย: ไม้ที่เปิดอยู่มี SL/TP ที่ OANDA อยู่แล้ว แค่จะไม่เปิดไม้ใหม่
- เปิดบอทซ้ำโดยไม่ตั้งใจไม่ได้ — ตัวที่สองจะขึ้น "Another bot is already running" แล้วปิดตัวเอง

---

## Web Dashboard
เปิดดูได้จากเบราว์เซอร์: NAV, กำไร/ขาดทุนวันนี้เทียบลิมิต, สถานะตัวกรอง (ไม้แพ้วันนี้, ช่วงข่าว) + ตารางข่าวที่จะมาถึง, กราฟราคา + EMA + จุดสัญญาณ + เส้น SL/TP ของไม้ที่เปิด,
กราฟมูลค่าพอร์ต, ADX, ไม้ที่เปิด/ปิด และเหตุการณ์ล่าสุด · รีเฟรชเองทุก 30 วินาที · ใช้ได้บนมือถือ

**ความปลอดภัย**
- เป็นอีก container (`xau-dashboard`) ที่ mount ข้อมูลแบบ **read-only** — ส่งหรือปิดออเดอร์ไม่ได้
- ผูกกับ `127.0.0.1:8080` บน VPS เท่านั้น — ไม่เปิด port สู่อินเทอร์เน็ต ufw ไม่ต้องแก้
- ตั้ง `DASHBOARD_PASSWORD` ใน `.env` เพื่อให้ต้องล็อกอินอีกชั้น (แนะนำ)
- Chart.js อยู่ในโปรเจกต์ (`bot/static/`) ไม่โหลดจาก CDN

**เปิดดูจาก PC / มือถือ ผ่าน SSH tunnel**
```bash
ssh -N -L 8080:127.0.0.1:8080 trader@<vps-ip>
# แล้วเปิด http://localhost:8080
```
บนมือถือใช้แอป SSH ที่ทำ port forwarding ได้ (เช่น Termius) หรือถ้ามี WireGuard/Tailscale เข้า VPS อยู่แล้ว
เปลี่ยน `ports` ใน `docker-compose.yml` ให้ผูกกับ IP ของ VPN แทน `127.0.0.1`
**อย่า** ผูกกับ `0.0.0.0` บน VPS ที่ออกอินเทอร์เน็ตตรงๆ

**ลองดูหน้าตาบน PC โดยไม่ต้องมี OANDA** (ข้อมูลปลอมทั้งหมด)
```bash
pip install -r requirements.txt
DATA_DIR=./demo-data python -m bot.demo
DATA_DIR=./demo-data python -m bot.dashboard     # เปิด http://localhost:8080
```
(PowerShell: `$env:DATA_DIR="./demo-data"; python -m bot.demo; python -m bot.dashboard`)

---

## คำสั่งดูแลประจำวัน (บน VPS ใน `/opt/xau-bot`)
| งาน | คำสั่ง |
|---|---|
| ดู log สด | `docker compose logs -f --tail 100 bot` |
| สถานะ + event ล่าสุด | `docker compose exec bot python -m bot.status 30` |
| สถานะ container / health | `docker compose ps` |
| **Kill switch** (ปิดไม้ + หยุดเข้าใหม่) | `docker compose exec bot touch /data/KILL` |
| กลับมาเทรดต่อ | `docker compose exec bot rm /data/KILL` |
| หยุดบอท (ไม้ที่เปิดอยู่ยังมี SL/TP ฝั่งโบรก) | `docker compose stop` |
| เริ่มใหม่ | `docker compose up -d` |

## ขั้นตอนก่อนใช้เงินจริง (แนะนำ)
1. Backtest หลายปี ผลรายปีรับได้ และ Max drawdown อยู่ในระดับที่ทนไหว
2. Practice + `DRY_RUN=true` 1–2 สัปดาห์ — ดูว่าสัญญาณ/ขนาดไม้ตรงที่คาด
3. Practice + `DRY_RUN=false` อย่างน้อย 1–3 เดือน — เทียบผลจริงกับ backtest ช่วงเดียวกัน
4. Live: token ใหม่จากบัญชี live, `OANDA_ENV=live`, `ALLOW_LIVE=yes`, เงินก้อนเล็ก, `RISK_PCT` ต่ำ

## โครงสร้าง
```
bot/
  config.py      อ่านค่าจาก env + กันรัน live โดยไม่ตั้งใจ
  broker.py      เลือกโบรกตาม BROKER
  mt5.py         ตัวเชื่อม MetaTrader 5 (Windows) — แปลง lot ↔ oz จาก tick value ของโบรก
  oanda.py       REST client OANDA v20 (candles, pricing, orders, trades) + retry
  indicators.py  EMA, ATR, ADX (Wilder)
  strategy.py    กลยุทธ์ EMA + ตัวเลือกกลยุทธ์ (ใช้ร่วมกันทั้ง live และ backtest)
  amd.py         กลยุทธ์ AMD / Power of 3
  risk.py        คำนวณขนาดไม้ + daily loss limit
  store.py       SQLite journal (/data/journal.sqlite)
  main.py        loop หลัก
  backtest.py    ดึงข้อมูล + backtest
  status.py      สรุปสถานะ (CLI)
  guards.py      ตัวกรองก่อนเข้าไม้ (ลิมิตรายวัน, ไม้แพ้ต่อวัน, ข่าว)
  news.py        ปฏิทินข่าว ForexFactory / CSV
  lock.py        กันรันบอทซ้อน
  dashboard.py   Web dashboard (read-only)
  demo.py        สร้างข้อมูลปลอมไว้ดูหน้า dashboard
  static/        หน้าเว็บ + Chart.js
deploy/          setup-vps.sh, deploy.sh
run-local.ps1    รันบน Windows โดยไม่ใช้ Docker
tests/           unit tests (pytest)
```

รัน test บนเครื่อง: `pip install -r requirements.txt pytest && python -m pytest tests`
