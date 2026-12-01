# Delta Force Auction Sniper

> 三角洲行动 · 交易行枪皮自动抢购工具
>
> 纯外部实现：**只截屏识别 + 模拟鼠标**。不读内存、不注入 DLL、不改游戏文件、不依赖任何 Mod。

<p align="center">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white">
  <img alt="Platform" src="https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D4?logo=windows&logoColor=white">
  <img alt="Tests" src="https://img.shields.io/badge/Tests-133%20passed-brightgreen">
  <img alt="Status" src="https://img.shields.io/badge/Status-research-orange">
</p>

---

## 免责声明

**请务必在阅读并理解以下内容后再使用本项目。**

1. **本项目仅用于个人学习与技术研究**，研究对象是「屏幕识别 + 输入模拟」这类通用桌面自动化技术。
2. **使用本项目违反游戏用户协议**，可能导致账号被封禁、资产被清空。游戏客户端具备反作弊与行为检测能力（截图左上角的 UID 水印会随会话变化），**本项目无法规避这些检测**。
3. 作者**不对**因使用本项目造成的任何损失负责，包括但不限于账号封禁、游戏资产损失、充值消费、电脑异常。
4. **严禁将本项目用于商业用途**、代练/代抢服务、批量账号运营或任何形式的牟利行为。
5. 本项目**不包含**任何绕过反作弊的机制：不读写游戏内存、不注入 DLL、不加载驱动、不修改游戏文件、不伪造硬件特征。所有输入均通过 Windows 官方 `SendInput` API 发出，与真人操作走同一条系统路径。
6. 若你是游戏开发商或权利人并希望停止本项目，请通过 Issue 联系，本项目会立即停止维护。
7. **下载或运行本项目即表示你已知悉并接受上述全部条款，并自行承担全部后果。**

> 如果你只是想学习「OpenCV 模板匹配 / HSV 颜色分割 / OCR / Windows 窗口与输入自动化」，本项目的代码结构可以作为参考，完全不需要真的去跑它。

---

## 功能介绍

### 核心能力

| 功能 | 说明 |
|---|---|
| **点亮即点** | 监测「我的关注」右下角按钮，一旦从「公示中」变为可购买状态，立即点击进入二级界面。**不需要等倒计时归零**——按钮亮起就是信号 |
| **连点抢购** | 进入二级「外观购买」界面后，用 OCR 读倒计时，剩余 ≤ 1 秒时开始连续点击，直到窗口消失。点击间隔 **40~110ms 随机**，落点带 ±2px 随机偏移 |
| **刷新循环** | 一轮抢完自动点右上角环形刷新按钮，等列表重新加载后继续下一轮，可无限循环 |
| **自愈容错** | 除 F12 急停外，任何异常（余额不足、窗口卡住、刷新失败、失去前台、识别异常、代码异常）都会自动把界面拉回列表并从「监测购买按钮」重来 |
| **余额保护** | 识别到「三角币不足」横幅时只点「取消」，**任何情况下都不会点「充值」**（那会真实扣费） |
| **安全阀** | F12 全局急停、点击预算、最小点击间隔、连点次数/时长上限、每帧前台复验、坐标越界自检 |

### 技术特性

- **无需固定坐标**：所有 UI 元素通过布局文件表达为「参考分辨率下的 ROI」，运行时按实际客户区等比换算，同一份布局同时适配 1365×768 与 4K
- **纯像素判别，不依赖 OCR 判状态**：按钮「公示中 / 可购买」用 HSV 绿色描边覆盖率判定（实测 0% vs 5.6%），二级界面用背景遮罩亮度分布判定（暗像素比 0.00 vs 0.64 vs 0.99）
- **OCR 只用于读倒计时**：RapidOCR 仅识别不检测，单次 7~12ms，足够 4Hz 轮询
- **抓屏性能**：dxcam（Desktop Duplication）优先，mss 兜底；4K 全屏降到 1920 识别，实测 p50 ≈ 7ms
- **可离线调试**：`overlay` 把 ROI 画回截图、`record` 录制帧序列、`--image` 参数对单张截图跑完整判定，都不需要开游戏
- **全程留证据**：每次运行输出 `result.json` + 首帧/末帧带框截图 + 结构化日志，出错可完整复盘

---

## 快速开始

### 环境要求

| 项 | 要求 | 说明 |
|---|---|---|
| 系统 | Windows 10 / 11 x64 | 依赖 Desktop Duplication 与 SendInput |
| 权限 | **管理员（真实点击必需）** | 游戏进程完整性级别更高，非管理员进程的点击会被系统静默丢弃 |
| Python | 3.11（3.12 可用，3.13 不建议） | 3.13 的部分轮子不全 |
| 显示 | 16:9，任意缩放 | 已验证 4K + 150% 缩放 |
| 游戏模式 | 无边框全屏或窗口化 | 独占全屏下 Desktop Duplication 可能抓不到画面 |

### 安装

```powershell
git clone <this-repo>
cd auction-sniper

uv venv --python 3.11 .venv
uv pip install -e ".[dev,ocr]"
```

（也可以用 `python -m venv .venv` + `pip install -e ".[dev,ocr]"`）

> `ocr` 是可选的：不装也能跑，但无法读倒计时，连点只能等按钮点亮后才开始。

### 自检

```powershell
.\.venv\Scripts\Activate.ps1
sniper doctor
```

会依次检查：依赖、DPI 感知、管理员权限、抓屏延迟、游戏窗口、布局越界、参考图回归。

### 一分钟上手

```powershell
# 1) 确认能抓到游戏画面（会打印 p50/p95 延迟并存一张样张）
sniper capture-test

# 2) 进游戏「我的关注」页面，看 ROI 是否贴合（q 退出）
sniper overlay --cards

# 3) 干跑：只识别不点击，确认判定正确
sniper snipe-flow

# 4) 真实执行（管理员窗口）
sniper snipe-flow --live --loop
```

---

## 使用方法

### 两种启动方式

项目根目录提供了两个批处理文件，双击即可：

| 文件 | 用途 |
|---|---|
| `run.cmd` | 普通权限。双击显示命令菜单；也可 `run.cmd doctor` 这样带参数调用 |
| `admin-terminal.cmd` | 弹出 UAC，打开一个**已激活虚拟环境的管理员命令行**。真实点击必须用它 |

### 命令一览

| 命令 | 作用 | 会点击吗 |
|---|---|---|
| `sniper doctor` | 环境自检（依赖/DPI/权限/抓屏/窗口/布局/参考图） | 否 |
| `sniper version` | 显示版本、代码路径、最新改动时间（确认跑的是新代码） | 否 |
| `sniper windows --all` | 列出所有窗口，用于确定 `window.title_keywords` | 否 |
| `sniper capture-test` | 抓屏延迟与黑帧检测，保存样张 | 否 |
| `sniper overlay --cards` | 实时把 ROI/掩码画在画面上（`q` 退出） | 否 |
| `sniper overlay --image <png> --masks --cards --save out.png` | 对静态截图做同样的可视化 | 否 |
| `sniper calibrate --live` | 交互式标定 ROI，自动生成 `config/layouts/<W>x<H>.yaml` | 否 |
| `sniper record --fps 10 --diff 1.0` | 录制帧序列（F9 打标记 / F12 停止） | 否 |
| `sniper ocr-check --image <png> --roi dialog_countdown` | 对指定区域做 OCR 并解析倒计时 | 否 |
| `sniper input-probe --i-understand` | 探测游戏接受哪种点击方式 | **是** |
| `sniper input-probe --hold-sweep 30,50,70,90,120` | 扫描最短可用按压时长（提高连点频率） | **是** |
| `sniper click-test --roi btn_refresh --i-understand` | 点击回显测试：验证点击是否真的生效 | **是** |
| `sniper snipe-once` | 只做「点亮即点」这一件事 | 否（加 `--live` 才会） |
| `sniper snipe-flow` | 完整两段式流程 | 否（加 `--live` 才会） |

### `snipe-flow` — 主流程

```powershell
# 干跑（默认）：识别 + 定位，不发任何输入
sniper snipe-flow

# 离线判定某张截图（不抓屏、不点击）
sniper snipe-flow --image assets\reference\balance_banner_1365x768.png
sniper snipe-flow --image assets\reference\buy_dialog_1365x768.png --burst

# 真实点击解锁按钮（不购买）
sniper snipe-flow --live

# 单次购买（不连点）
sniper snipe-flow --live --allow-buy

# 连点抢购
sniper snipe-flow --live --burst

# 刷新循环（无限轮，F12 结束）
sniper snipe-flow --live --loop

# 刷新循环，最多 10 轮
sniper snipe-flow --live --loop 10
```

退出码：

| 码 | 含义 |
|---|---|
| `0` | 正常（已点击 / 已定位 / 循环正常结束） |
| `3` | 超时未等到可购买按钮 |
| `4` | F12 急停 |
| `5` | 游戏不在前台 |
| `6` | 需要管理员权限 |
| `7` | 余额不足 |

### 典型工作流

```
┌─ 等待「公示中」按钮点亮 ──────────────┐
│  20Hz 轮询，连续 2 帧确认             │
└──────────────┬───────────────────────┘
               ▼ 点击解锁
┌─ 二级「外观购买」界面 ───────────────┐
│  OCR 读倒计时 → 剩余 ≤1s              │
│  随机间隔连点（40~110ms）             │
└──────────────┬───────────────────────┘
               ▼ 窗口消失
┌─ 等待 1s（等收起动画） ──────────────┐
│  点右上角刷新 → 等列表稳定            │
└──────────────┬───────────────────────┘
               └──────► 回到开头，无限循环
```

### 运行时快捷键

| 键 | 作用 |
|---|---|
| `F12` | **紧急停止**（所有命令都响应，立即中止且不再点击） |
| `F9` | 打标记（录制 / 调试时写进 `markers.jsonl`） |

### 输出与复盘

每次运行会在 `recordings/<命令>_<时间>/` 留下：

| 文件 | 内容 |
|---|---|
| `result.json` | 结构化结果：每轮的状态、坐标、点击次数、间隔、自愈次数、停止原因 |
| `first.png` / `last.png` / `after_click.png` | 关键帧原始截图 |
| `*_roi.png` | 带 ROI 框的标注图 |

日志在 `logs/<时间>_<命令>.log`（文本）与 `.jsonl`（结构化），每次启动都会写入代码版本与完整命令行。

---

## 配置

所有参数集中在 [`config/settings.yaml`](config/settings.yaml)，由 pydantic 严格校验（拼错字段会直接报错，避免"配置错了还去点"）。

```yaml
window:      # 目标窗口关键字、是否要求前台
capture:     # 抓屏后端、识别宽度（4K → 1920）、黑帧阈值
safety:      # dry_run、F12 热键、点击预算、最小点击间隔、点击方式
layouts:     # 布局目录
snipe:       # 点亮即点的轮询频率、确认帧数、超时、按压时长
buy:         # 二级界面：弹窗超时、稳定判定、连点间隔/上限、是否允许购买
loop:        # 刷新循环：轮数、刷新延迟、空轮退避、自愈开关、异常退避
```

常用参数：

| 参数 | 默认 | 说明 |
|---|---|---|
| `safety.dry_run` | `true` | 全局演练开关；命令行 `--live` 会覆盖为 false |
| `snipe.poll_hz` | `20` | 监测按钮的频率 |
| `snipe.trigger_remaining_s` | `1.0` | 连点触发阈值（秒） |
| `buy.burst_click_min_ms` / `max_ms` | `40` / `110` | 连点间隔随机区间 |
| `buy.burst_press_ms` | `50` | 按下时长（实测 30ms 即可被接受） |
| `buy.max_burst_clicks` / `max_burst_s` | `40` / `15` | 单次连点的次数与时长上限 |
| `loop.max_rounds` | `0` | 循环轮数，0 = 无限 |
| `loop.refresh_delay_ms` | `1000` | 窗口消失后延迟多久再点刷新 |
| `loop.recover_no_balance` | `true` | 余额不足时自动点「取消」继续（不会点「充值」） |
| `loop.recover_close_dialog` | `true` | 二级窗口卡住时按 Esc 关闭 |

### 适配你的分辨率

布局 [`config/layouts/_base.yaml`](config/layouts/_base.yaml) 基于 1365×768 实测坐标，运行时按客户区等比缩放，**通常 4K 直接可用**。

若游戏 HUD 缩放与分辨率不成比例，用标定工具生成专用布局：

```powershell
sniper calibrate --live     # 拖框调整，s 保存为 config/layouts/3840x2160.yaml
```

保存时会自动从 6 张卡片框反推网格参数（列坐标、行坐标、卡片尺寸），不需要手写。

---

## 工作原理

### 识别层（不依赖 OCR 判状态）

| 判定项 | 方法 | 实测区分度 |
|---|---|---|
| 按钮「公示中 / 可购买」 | HSV 绿色描边覆盖率 + 外框尺寸 | 0.000 vs 0.056 |
| 价格「绿字 / 红字（余额不足）」 | 红色像素计数 | 0 vs ~180 px |
| 二级界面是否存在 | 纯背景区域亮度直方图（暗/亮像素比） | 暗 0.00 / 0.64 / 0.99 |
| 余额不足横幅 vs 购买弹窗 | 横幅左带的中间调比例 | 0.57~0.78 / 0.00 / **1.00** |
| 倒计时 | RapidOCR（仅识别，7~12ms） | `剩余：1分40秒` → 100s |

> 关键教训：绿色掩码的饱和度下限必须 ≥170。界面浅青底 `S≈110~130`，阈值放宽会让整帧 24% 被误判成绿色（已有回归测试锁定）。

### 坐标系

```
布局空间（1365×768）
   └─ map_to() ─→ 客户区空间（物理像素，如 3840×2160）
                     └─ client_to_frame() ─→ 帧空间（降采样后，如 1920×1080，scale=0.5）
                                              └─ point_from_crop() ─→ 屏幕坐标（点击用）
```

坐标换算出任何一处错位，点击都会落到别的地方。项目为此做了两件事：

1. `Frame.point_from_crop()` 走与裁剪**完全一致**的映射链路；
2. 点击前自检：换算结果必须落在目标按钮 ROI 内（容差 6px），否则**拒绝点击并报错**。

### 输入层

只用 Windows 官方 **`SendInput`**（`MOUSEEVENTF_MOVE | ABSOLUTE` + 按下/按下松开），与真人操作同一条系统路径。

明确不使用：

| 已排除 | 原因 |
|---|---|
| `PostMessage` 投递 `WM_LBUTTONDOWN` | 窗口消息注入，反作弊重点标记行为 |
| 内核驱动（Interception 等） | 需装驱动，行为特征明显 |
| DLL 注入 / 读写内存 | 触碰反作弊核心红线 |
| 固定节奏连点 | 不做机械式重复 |

### 安全设计

| 机制 | 说明 |
|---|---|
| `dry_run` | 默认开启，只识别不输入 |
| 点击预算 | 单轮上限 + 可配置全局上限 |
| 最小间隔 | 普通模式 250ms，连点期间可降到 30ms |
| 上限约束 | 连点次数、连点时长、等待时长均硬性封顶 |
| 前台复验 | 每次点击前确认游戏仍在前台 |
| 坐标自检 | 越界即拒绝 |
| F12 急停 | 全局热键，任意时刻生效，含延迟等待期间 |
| 看门狗 | 主循环心跳超时即停止输入 |
| 余额保护 | 绝不点「充值」 |

---

## 目录结构

```
├─ config/
│  ├─ settings.yaml          全局参数
│  └─ layouts/_base.yaml     ROI 与商品卡网格（参考分辨率坐标）
├─ src/auction_sniper/
│  ├─ geometry.py            矩形与坐标换算
│  ├─ layout.py              布局模型（ROI / 网格 / 缩放）
│  ├─ config.py              配置模型（pydantic 严格校验）
│  ├─ safety.py              dry-run / 点击预算 / 急停
│  ├─ win/                   dpi · window · capture · input · hotkey · elevation
│  ├─ vision/                frame · color · button · dialog · ocr · parse
│  ├─ flows/                 click_once · buy_flow · refresh_loop
│  └─ commands/              doctor · overlay · calibrate · record · snipe-flow …
├─ tests/                    133 个测试
├─ assets/reference/         真实截图（回归基准）
├─ run.cmd / admin-terminal.cmd
└─ pyproject.toml
```

---

## 常见问题

<details>
<summary><b>点击后完全没反应</b></summary>

两个必要条件缺一不可：

1. **以管理员权限运行**。游戏进程完整性级别更高时，系统会静默丢弃非管理员进程的 `SendInput`（表现为鼠标能移动、点击无效）。用 `sniper doctor` 看「目标完整性」一行。
2. **按压时长足够**。本作实测 45ms 会被丢弃、140ms 生效；用 `sniper input-probe --hold-sweep 30,50,70,90,120` 复测你的环境。
</details>

<details>
<summary><b>抓到的画面是黑屏 / 别的窗口</b></summary>

- 独占全屏下 Desktop Duplication 可能拿不到画面 → 改成「无边框全屏」或「窗口化」；
- 游戏不在前台时会抓到遮挡它的窗口 → 程序会尝试自动置前，失败则提示先切到游戏；
- 用 `sniper capture-test` 确认样张是否为游戏画面。
</details>

<details>
<summary><b>提示「点击点越界，拒绝点击」</b></summary>

说明布局与当前界面不匹配（分辨率/UI 缩放变了）。运行 `sniper overlay --cards` 看 ROI 是否贴合，不贴合就用 `sniper calibrate --live` 重新标定。
</details>

<details>
<summary><b>连点频率不够快</b></summary>

调 `buy.burst_press_ms`（按压时长）与 `buy.burst_click_min_ms/max_ms`（间隔），并把 `buy.burst_min_gap_ms` 降到 20~30ms。按压时长越短频率越高，但太短会被游戏丢弃——用 `--hold-sweep` 找你的下限。
</details>

<details>
<summary><b>循环一直在空转（等不到可购买按钮）</b></summary>

商品可能已被买走或下架。程序会退避后继续监测，不会退出；按 F12 可结束。
</details>

---

## 开发

```powershell
# 全量测试（133 个）
.\.venv\Scripts\python.exe -m pytest -q

# 只看某一块
.\.venv\Scripts\python.exe -m pytest -q tests\test_button_golden.py
.\.venv\Scripts\python.exe -m pytest -q tests\test_refresh_loop.py
```

测试全部基于真实截图或纯函数，**无需启动游戏**：

| 测试文件 | 覆盖内容 |
|---|---|
| `test_geometry.py` / `test_frame_coords.py` | 坐标换算（含"旧算法会点到屏幕外"的回归） |
| `test_layout.py` | 布局缩放、卡片网格、越界检查 |
| `test_color_golden.py` / `test_button_golden.py` | 按钮三态、红/绿价格、绿色掩码不淹没背景 |
| `test_buy_flow.py` | 二级界面判定、余额不足、连点、弹窗消失即停 |
| `test_refresh_loop.py` | 循环编排、自愈、急停、无限轮 |
| `test_parse.py` | 倒计时解析（含 OCR 误识容错） |
| `test_safety.py` / `test_config.py` / `test_calibrate.py` | 安全层、配置校验、标定逻辑 |

修改识别阈值或坐标换算后，请先跑测试再上游戏。

---

## 许可与致谢

本项目仅供技术研究。使用的开源组件：OpenCV、RapidOCR（PP-OCRv4）、dxcam、mss、pydantic、loguru、pywin32、pynput。

再次提醒：**使用前请阅读并接受[免责声明](#免责声明)**。
