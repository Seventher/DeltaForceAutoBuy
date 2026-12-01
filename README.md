# 三角洲行动 · 交易行抢购自动化（P0 工具集）

纯外部方案：**只看屏幕 + 模拟输入**。不读内存、不注入 DLL、不改游戏文件、不依赖任何 Mod。

> ⚠️ 该自动化违反游戏用户协议，存在账号封禁风险（截图左上角还有随会话变化的 UID 水印，说明存在防作弊标记能力）。请自行评估，仅用于个人研究。
>
> 当前阶段：**P0（骨架 + 抓屏/标定/可视化/录制/点击回显）**，默认 `dry_run: true`，不会发出任何真实输入。

---

## 1. 环境要求

| 项 | 要求 | 说明 |
|---|---|---|
| 系统 | Windows 10/11 x64 | 依赖 Desktop Duplication / SendInput |
| 权限 | **管理员运行（必须）** | 本作以更高完整性级别运行，UIPI 会静默丢弃非管理员进程的点击 |
| Python | **3.11**（3.12 可用） | 3.13 的 OCR / dxcam 轮子不全 |
| 显示 | 16:9，缩放任意 | 已验证 4K + 150% 缩放（DPI 感知已在启动时设置） |
| 游戏 | 全屏（无边框）或窗口化 | **独占全屏** 下 dxcam 可能拿不到画面，先跑 `capture-test` 确认 |

### 输入方式（重要）

**只使用 Windows 的 `SendInput` 模拟鼠标** —— 这是系统级注入输入事件的标准 API，与真人操作走同一条路径。

明确**不使用**以下方式（容易被反作弊标记，代码里已移除）：

| 已排除 | 原因 |
|---|---|
| `PostMessage` / `SendMessage` 投递 `WM_LBUTTONDOWN` | 窗口消息注入，是最典型的可用特征 |
| 内核驱动注入（Interception 等） | 需装驱动，行为特征极明显 |
| DLL 注入 / 读写游戏内存 | 触碰反作弊核心红线 |
| 连点 / 高频抖动 / 坐标随机化 | 不为规避检测做拟人化处理 |

实测参数（`sniper input-probe` 测定）：

| 条件 | 结果 |
|---|---|
| 非管理员 + 45ms 按住 | 无效（鼠标能移动，点击无反应） |
| 管理员 + 45ms 按住 | 无效 |
| **管理员 + 140ms 按住** | **生效**（商品选择切换、按钮弹窗均正常） |

## 2. 安装

```powershell
cd F:\aiworkspace
uv venv --python 3.11 .venv
uv pip install -e ".[dev]"
```

## 3. 怎么运行（三种方式，任选）

### 方式一：双击 `run.cmd`（最简单，普通权限）

双击项目根目录的 [run.cmd](run.cmd) 会打印命令菜单；也可以带参数运行（在本目录的命令行里）：

```powershell
run.cmd doctor
run.cmd snipe-flow
run.cmd snipe-flow --image assets\reference\balance_banner_1365x768.png
```

### 方式二：普通命令行

```powershell
cd F:\aiworkspace
.\.venv\Scripts\Activate.ps1     # 激活后可直接用 sniper
sniper doctor
```

不激活也能跑，直接调可执行文件（任意目录均可）：

```powershell
F:\aiworkspace\.venv\Scripts\sniper.exe doctor
```

### 方式三：管理员命令行（真实点击必须用这个）

双击 [admin-terminal.cmd](admin-terminal.cmd) → UAC 点「是」→ 打开一个已激活虚拟环境的管理员窗口，
然后直接输入 `sniper snipe-flow --live`。

> 为什么必须管理员：游戏进程完整性级别更高，非管理员进程的 `SendInput` 会被系统静默丢弃
> （表现为鼠标能移动、点击完全没反应）。

## 4. 命令速查

```powershell
# 建议：用「管理员身份」打开终端后再执行，避免每次都弹 UAC
sniper doctor                      # 环境自检：依赖 / DPI / 权限 / 抓屏延迟 / 布局 / 参考图回归
sniper windows --all               # 列出所有窗口，用来确定 window.title_keywords
sniper capture-test                # 抓游戏窗口：p50/p95 延迟、黑帧检查、保存样张
sniper overlay --image <png> --masks --cards --save out.png   # 把 ROI/掩码画回截图
sniper overlay --cards             # 实时看 ROI 是否贴合游戏画面（q 退出）
sniper calibrate --live            # 实时标定 ROI，自动写 config/layouts/<W>x<H>.yaml
sniper record --fps 10 --diff 1.0  # 录帧（F9 打标记 / F12 停止），用于离线调参

# 输入可行性（只需做一次，结果写回 settings.yaml）
sniper input-probe --elevate --i-understand   # 逐种方式探测，确认 sendinput@140ms 生效

# 核心：点亮即点
sniper snipe-once                              # dry-run：识别 + 打印将点击的坐标，不发任何输入
sniper snipe-once --image <png>                # 离线判定（不抓屏、不点击），用于验证红价/绿价/公示中
sniper snipe-once --live --elevate             # 真实点击（管理员权限；点亮后点一次）

# 两段式：点亮即点 → 判定二级界面（含余额不足）
sniper snipe-flow                              # dry-run 全流程
sniper snipe-flow --live --elevate             # 真实点击解锁按钮（不会点「充值」「购买」）
sniper snipe-flow --live --elevate --allow-buy # 额外点击二级页的「购买」（单次）
sniper snipe-flow --live --elevate --burst     # 连点抢购：倒计时到点后随机间隔连点，直到窗口消失
sniper snipe-flow --image <png> --burst        # 离线模拟连点决策（只记录坐标，不发送）
sniper ocr-check --image <png> --roi dialog_countdown   # 验证倒计时 OCR 是否读得准
```

`snipe-once` 退出码：`0` 已点击/已定位、`3` 超时未点亮、`4` 急停、`5` 游戏不在前台、`6` 需要管理员权限。
`snipe-flow` 额外有 `7` = 余额不足。

每次运行都会在 `recordings/snipe_<时间>/` 留下 `result.json` + `first/last/after_click.png` 作为证据。

### calibrate 键位

| 键 | 作用 |
|---|---|
| 左键拖拽 | 给当前 ROI 重新框选 |
| 右键 | 恢复当前 ROI 的布局默认值 |
| `n` / `p` | 下一个 / 上一个 ROI |
| 方向键 / `i j k l` | 移动 1px / 10px |
| `[` `]` / `-` `=` | 宽 ∓1 / 高 ∓1 |
| `s` | 保存到 `config/layouts/<W>x<H>.yaml` |
| `r` / `x` | 当前 ROI 复位 / 全部复位 |
| `q` / `ESC` | 退出 |

ROI 列表里同时包含 6 张 `card_r{行}c{列}` 卡片框：**保存时会自动反推网格**（columns/rows/width/height），所以标 4K 时只要把每张卡的外框拖准即可。

## 4. 关键机制

* **坐标系**：所有 ROI 都以「客户区物理像素」表达，布局文件记录 `reference_size`，运行时按 `W/ref_w`、`H/ref_h` 等比换算，所以同一份 `_base.yaml`（基于 1365×768 实测）可直接用于 4K。若游戏内 HUD 缩放与分辨率不成比例，用 `calibrate` 生成 `<W>x<H>.yaml` 覆盖（`Settings.load_layout_for` 会优先使用同名文件）。
* **DPI**：启动即调用 `SetProcessDpiAwarenessContext(PER_MONITOR_AWARE_V2)`；本机 4K@150% 下系统度量与物理分辨率均为 3840×2160，点击坐标不会被虚拟化偏移。
* **抓屏**：`dxcam`（Desktop Duplication）优先，失败回退 `mss`。抓到的永远是**屏幕像素**，因此游戏窗口必须在前台（`window.require_foreground`），否则抓到的是遮挡它的窗口。
* **降采样**：`capture.downscale_width: 1920`，4K 帧缩到 1920×1080 再识别，实测 p50 约 7ms（4K→1080p），为「最后 5 秒 20Hz 轮询」留足预算。`Frame.scale` 记录换算比例，ROI 仍用客户区坐标书写。
* **状态判定（已实测）**：`btn_action` 同一个矩形内，公示中状态绿色像素为 **0**，可购买状态绿色覆盖率 **5.6%**；价格数字另有**红色**样式（余额不足时的 488/230），红字同样判为可购买。绿色掩码的饱和度下限必须 ≥170 —— 界面的浅青色底 `S≈110~130`，阈值放宽会让整帧 24% 被误判成绿色（`tests/test_color_golden.py` 已锁死这条回归）。
* **点亮即点**：只抓按钮周边 ~700×240 区域（4K 下单帧 2~5ms），20Hz 轮询，连续 2 帧判定可购买才点击。最后 5 秒按钮一亮就点，不需要等倒计时归零，也不需要 OCR。
* **二级界面识别（纯像素统计，无需 OCR）**：

  | 判定 | 方法 | 实测值（列表 / 外观购买 / 余额不足） |
  |---|---|---|
  | 有没有模态 | 纯背景带的暗/亮像素比 | 暗 0.00–0.01 / 0.64 / 0.99 |
  | 是不是余额不足 | 横幅左侧带的中间调比例 | 0.57–0.78 / 0.00 / **1.00** |

  模态有淡入动画，且 `dxcam` 在窗口切换瞬间会返回过期帧，因此先**丢帧 + 等画面静止**再判定。
* **余额不足的处置**：识别到常驻横幅「您当前的三角币不足」→ 立即终止，**绝不点击「充值」（会真实消费）、绝不点击「购买」**，留证据帧并提示充值。购买动作默认关闭（`buy.allow_buy: false`），需显式开启。
* **连点抢购（`--burst`）**：
  * 用 OCR（RapidOCR，仅识别不检测，单次约 **7~12ms**）读二级界面倒计时；
  * **剩余 ≤ 1s** 时开始连续点击；若界面里的倒计时是「上架剩余时长（>1 小时）」而按钮已点亮，则立即开始；
  * 每次点击后重新识别界面，**弹窗一消失立刻停止**；
  * 点击间隔在 `40~110ms` 之间**随机取值**，落点带 ±2px 随机偏移；
  * 按压时长 `50ms`（实测 30ms 即可被游戏接受，`input-probe --hold-sweep` 可复测）；
  * 连点期间安全层最小间隔降为 `30ms`（普通模式仍是 250ms），实际约 **6~7 次/秒**；
  * 硬性安全阀：最多 `40` 次 / 最长 `15s` / 点击预算 + F12 急停 + 每帧前台复验。
* **点击坐标先自检再发**：换算出的坐标必须落在目标按钮 ROI 内（容差 6px），否则**拒绝点击**并报错，避免坐标换算出错时点到界面其它位置。
* **只用 SendInput**：连点同样是系统级模拟鼠标事件，不涉及任何消息注入或驱动注入。
* **安全**：`dry_run`（默认开）、点击预算（`click_budget`）、最小点击间隔、F12 全局急停、看门狗、任何不确定状态一律不点击；点击前复验窗口仍在前台。

## 5. 首次在 4K 上标定（建议流程）

1. `sniper doctor` —— 确认 DPI/抓屏/窗口正常；
2. 进入「我的关注」页面，`sniper overlay --cards` 看默认布局是否已经贴合：
   * 完全贴合 → 直接可用（等比假设成立）；
   * 有偏差 → `sniper calibrate --live` 微调后保存，生成 `config/layouts/3840x2160.yaml`；
3. `sniper capture-test` 与 `sniper click-test --roi btn_refresh --i-understand` 验证「抓得到、点得动」；
4. `sniper record --fps 10` 录一段公示结束前后的画面，作为离线调参/回归素材。

## 6. 目录

```
config/settings.yaml        全局参数（窗口关键字/抓屏/安全/日志）
config/layouts/_base.yaml   实测 ROI + 卡片网格（1365x768 参考系）
src/auction_sniper/
  geometry.py  layout.py  config.py  logs.py  safety.py
  win/      dpi.py window.py capture.py input.py hotkey.py
  vision/   frame.py color.py button.py dialog.py   (OCR/解析在 P1 后续)
  flows/    click_once.py buy_flow.py
  commands/ doctor windows capture_test overlay calibrate record click_test input-probe snipe-once snipe-flow
tests/       布局缩放、颜色阈值、标定逻辑、安全层回归
assets/reference/  三张参考截图（回归测试用）
```

## 7. 下一步（P1）

* OCR 接入（RapidOCR）+ 倒计时/价格/成色解析器；
* 关注列表全量扫描与多目标按解锁时间排序（`pages/` + `flows/` 扩展）；
* 购买成功/失败的结果识别（需要真实成交样本）。

## 8. 余额不足时怎么用

余额为 0 时列表按钮价格会显示为**红色**，点击后会弹出常驻横幅「您当前的三角币不足，是否前往充值?」。

程序的处理：

1. 若界面上已有该横幅 → `snipe-flow` 会在**前置检查**阶段直接判定 `no_balance`，**不点击任何按钮**（包括「取消」和「充值」），退出码 `7`；
2. 若点击解锁后才弹出横幅 → 二级判定同样返回 `no_balance`，**不会点「充值」也不会点「购买」**，并保存证据帧；
3. 想避免"余额为 0 还去点"的空转，可临时把 `snipe.allow_red_price` 设为 `false`（价格红=余额不足时不点）。

充值后继续流程：

* 列表按钮价格变绿 → `sniper snipe-flow --live` 正常走完"点亮即点 + 二级判定"；
* 确认二级界面识别无误后，再把 `buy.allow_buy` 打开（或加 `--allow-buy`）才会点「购买」。
