# PaXini Python SDK

用 Qt 界面、Python 或命令行采集 PX6D 六维力和 PX6AX GEN4 多路触觉数据。项目为独立的第三方实现，核心 SDK 只依赖 [pySerial](https://pypi.org/project/pyserial/)，支持 Python 3.10 及以上版本。已在 Ubuntu 22.04 上测试。

[安装](#安装) · [快速开始](#快速开始) · [PX6D 滤波](#px6d-滤波) · [实时监视器](#实时监视器) · [Python API](#python-api) · [数据记录](#数据记录) · [常见问题](#常见问题) · [开发与测试](#开发与测试) · [免责声明](#免责声明) · [致谢](#致谢) · [许可证](#许可证)

| 设备 | Python 接口 | 输出 | 记录格式 |
| --- | --- | --- | --- |
| PX6D-75 USB | `paxini_sdk.px6d.USB` | 三轴力（N）和三轴力矩（N·m） | CSV |
| PX6AX GEN4 + PXSR-STDOT04B 高速板 | `paxini_sdk.gen4.HighSpeedBoard` | 各模组合力和每个测点的三轴分布力 | JSONL |

## 安装

在项目根目录执行以下命令。已安装的环境只需运行 `source .venv/bin/activate`。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
paxini --help
```

<details>
<summary>离线安装</summary>

解压离线包，进入含有 `pyproject.toml` 和 `dist/*.whl` 的目录。创建并激活虚拟环境后，使用随包提供的 SDK 和 pySerial 安装文件。

```bash
python -m pip install --no-index --find-links=dist paxini-lab-sdk
```

</details>

## 快速开始

连接设备后运行 `paxini list`。该命令只枚举串口。根据接入的设备选择一组命令。

```bash
# PX6D 六维力
paxini px6d probe
paxini px6d once
paxini px6d stream --seconds 5
```

```bash
# GEN4 触觉阵列
paxini gen4 probe
paxini gen4 once
paxini gen4 stream --seconds 5
```

- `probe` 查询固件版本。GEN4 还会显示回传模式、启用槽位、测点数和错误码。
- `once` 读取一帧。GEN4 终端预览只展示每个模组的第一个测点，完整阵列可通过 Python 或 `record` 获取。
- `stream` 默认运行 5 秒，终端每秒最多刷新 4 次。按 Ctrl+C 可提前停止。结束时查看接收频率、队列溢出和无效帧计数。

只有一个匹配的候选端口时，CLI 会自动选择。USB 描述可能相同，连接多台设备时请核对 `paxini list` 的结果，用 `--port` 指定端口。长期使用建议选用 `/dev/serial/by-id/` 下的稳定路径。

```bash
paxini gen4 probe --port /dev/ttyACM0
```

也可以用 `python -m paxini_sdk` 代替 `paxini`。更多选项见 `paxini px6d --help` 和 `paxini gen4 --help`。

## PX6D 滤波

PX6D 的 SDK、CLI 和 Qt 共用两种主机端滤波器。默认关闭，六轴独立计算，保留原始时间戳和单位。滤波不改变设备配置或 USB 采集频率。GEN4 沿用原有流程。

| 方式 | CLI 示例 | Qt 可选参数 |
| --- | --- | --- |
| 滑动均值 | `paxini px6d stream --filter mean --window 5` | 5、10、20、50、100 点 |
| 一阶低通 | `paxini px6d stream --filter lowpass --cutoff 20` | 5、10、20、50、100、200 Hz |

**Qt**　运行 `paxini gui`，在 PX6D 面板点击 **滤波 关** 打开滤波，选择方式和参数。点击 **叠加原始** 可用浅色线对比滤波前的曲线，深色线和数字显示滤波结果。两条曲线使用相同的软件零点。改变滤波参数、重新连接、恢复显示或改变零点时会清空曲线和滤波历史。调零时仍用原始帧做稳定性检查。可运行 `paxini gui --demo` 查看模拟效果。

**CLI**　`stream` 逐帧计算后再限速打印，同一时间戳的两行分别显示原始值和滤波值。`record` 开启滤波时同时保存两组结果。省略 `--filter` 或指定 `--filter off` 只输出原始值。`once` 和 `probe` 不做滤波。

```bash
paxini px6d record --filter lowpass --cutoff 20 --seconds 10 -o force_filtered.csv
```

**Python**　为每路数据单独创建滤波器。连续采集时按顺序将每一帧传给 `update()`，保留返回的 `Wrench` 和输入原值。重新采集时调用 `reset()` 或新建实例。

```python
from paxini_sdk.px6d import USB, LowPass, MovingAverage

smoother = MovingAverage(window=5)
# 如需低通，将上一行改为 smoother = LowPass(cutoff_hz=20, sample_rate_hz=1000)
with USB("/dev/ttyACM1") as sensor, sensor.streaming():
    for i in range(1000):
        raw = sensor.read()
        smooth = smoother.update(raw)
        if i % 100 == 0:
            print(raw.timestamp_ns, raw.fz, smooth.fz)
```

手册第 4.3 节列出均值和低通两种方式，配图展示 5 点均值。这里的具体算法和低通初值由 SDK 选择。滑动均值默认 5 点，启动时对已有样本求均值。低通默认 20 Hz，第一帧作为初值，截止频率须大于 0 且小于采样率的一半。CLI 和 Qt 按 1000 Hz 连续采样计算。窗口越长或截止频率越低，曲线通常越平滑，响应也越慢，短时峰值可能减小。

## 实时监视器

Qt 6 界面是可选组件。源码安装时在项目根目录执行以下命令。已装好界面时直接运行 `paxini gui`。

```bash
python -m pip install -e '.[gui]'
paxini gui
```

使用 Linux x86_64 离线包时，在解压后的项目根目录执行 `python -m pip install --no-index --find-links=dist 'paxini-lab-sdk[gui]'`。Qt 界面需要桌面显示环境。

![双设备实时监视器演示，显示模拟的六轴波形和两路触觉分布](docs/monitor.png)

1. 在 PX6D 或 GEN4 面板核对串口。如果显示 **待授权**，点击 **授权串口**，在系统弹窗中完成认证。已有读写权限时直接点击 **连接设备**。两台设备可同时连接，请分别选择不同串口，并先退出占用该端口的命令行采集程序。
2. PX6D 显示最近 6 秒的力与力矩曲线。GEN4 按实际槽位显示三轴合力、当前帧的测点 Fz 绝对值峰值和非零测点数。颜色表示每个测点的 Fz 绝对值，色标上限随当前帧动态调整。悬停可查看带符号的三轴值和原始计数。
3. 默认点阵按测点编号排列。点击 **载入坐标** 选择厂商提供的 XLSX 坐标表，按 XY 投影查看。同一张表用于所有点数匹配的槽位，请确认模组型号一致。也可在启动时传入 `paxini gui --coordinates /path/to/coordinates.xlsx`。
4. **暂停显示** 只冻结图形和读数，后台采集与统计继续。**断开连接** 或关闭窗口会尝试停止回传并释放串口。连接时不会自动调零或修改回传模式。

无硬件时运行 `paxini gui --demo` 即可查看上图的模拟数据。演示模式不访问串口，可试用软件调零，跳过波动检查，禁用硬件调零。需逐帧保存时请使用下方的 [数据记录](#数据记录) 命令。

### 零点校准

确认传感器空载、静止，夹爪张开且触觉表面无接触。连接并收到实时数据后，在面板下方选择调零方式。暂停显示时无法开始调零。

| 操作 | 影响范围 | 恢复方式 |
| --- | --- | --- |
| 软件调零 | PX6D 六轴，或 GEN4 选中槽位的合力和每个测点的三轴值。可选全部槽位 | 点击 **撤销软件调零** 清除所选偏置。断开后自动清除全部软件偏置 |
| 硬件调零 / 整板调零 | PX6D 设备或 GEN4 高速板连接的全部模组。GEN4 须先选 **全部槽位** | 修改设备零点，界面无法撤销 |

软件调零只影响当前窗口的显示。程序以约 0.6 秒内每次刷新取到的最新原始帧计算平均值，GEN4 按整数计数取整。重新调零会替换所选范围的偏置。硬件调零需明确确认，程序在稳定性检查通过后清除该设备的软件偏置，停止回传，发送一次调零命令。收到成功应答后重新开始采集，帧数重新统计。若未确认成功，请先检查设备实际读数，不要盲目重试。

两种方式都检查采样连续性和波动，至少需要 10 个样本，间隔不超过 200 ms。任一轴的峰峰值超出以下界面阈值时取消调零。PX6D 力为 0.5 N，力矩为 0.03 N·m，GEN4 合力为 1 N，单测点为 0.5 N。这些是程序采用的经验阈值，与厂商精度指标无关。稳定性检查无法识别静止负载。调零不包含量程标定或重力补偿。

## Python API

示例中的串口号仅供参考。设备上下文负责连接和关闭串口，`streaming()` 负责启动和停止回传。

### PX6D 六维力

```python
from paxini_sdk.px6d import USB

with USB("/dev/ttyACM0") as sensor:
    frame = sensor.read_once()
    print("力 (N)", frame.fx, frame.fy, frame.fz)
    print("力矩 (N·m)", frame.mx, frame.my, frame.mz)

    with sensor.streaming():
        for _ in range(1000):
            sample = sensor.read()
        print(sample.timestamp_ns, sample.fz, sensor.get_frequency())
```

PX6D 当前支持 USB，自动回传使用手册规定的 1 kHz 启动命令。RS485、CAN 和 CAN-FD 仅预留协议名称。空闲时可调用 `set_report_frequency(hz)`，取值为 4 到 1000 之间的 4 的整数倍。启动自动回传后请实测接收频率，固件可能覆盖先前设置。

### GEN4 多路触觉

```python
from paxini_sdk.gen4 import HighSpeedBoard

with HighSpeedBoard("/dev/ttyACM1") as board:
    print(board.discover(), board.get_mode(), board.get_errors())
    with board.streaming():
        frame = board.read()
        for module in frame.modules:
            print(module.slot, module.force_n, len(module.taxels_raw))
            print(module.taxels_raw[:2], module.taxels_n[:2])
```

槽位从 0 开始，可以不连续。例如启用槽位 5 和 9 时，`frame[5]` 和 `frame[9]` 分别访问这两路。先用 `discover()` 确认槽位编号。单帧读取使用 `board.read_once()`，也可传入 `slot=5` 单独读取一路。

| 回传模式 | `force_n` | `taxels_n` |
| --- | --- | --- |
| 1 | 三轴合力 | 空元组 |
| 2 | `None` | 各测点的三轴分布力 |
| 3 | 三轴合力 | 各测点的三轴分布力 |

连续采集沿用板卡的回传模式。停流后可用 `board.set_mode(3)` 同时回传两类数据。该设置只控制回传内容，不能切换模组与高速板之间的总线协议。

> **力值换算**　SDK 按完整 16 位合力和 8 位分布力解码。默认 `force_scale=0.05`、`taxel_scale=0.1`，单位为 N/计数。夹爪手册和随板例程对合力的换算有差异，用于控制或训练前请用已知载荷核验。原始计数保存在 `force_raw` 和 `taxels_raw`。

需要测点位置时，可用 `paxini_sdk.gen4.load_coordinates(path, expected_count=135)` 读取厂家提供的 XLSX 坐标表。按模组型号选择表格，点数相同的模组也可能有不同的坐标。

## 数据记录

```bash
paxini px6d record --seconds 60 -o force.csv
paxini gen4 record --seconds 60 -o touch.jsonl
```

`record` 默认采集 10 秒，逐帧保存，省略 `-o` 时按设备和当前时间命名。收到第一帧后才创建文件，已有文件不会被覆盖。

- **CSV** 每行保存 `timestamp_ns`、`fx_N`、`fy_N`、`fz_N`、`mx_Nm`、`my_Nm`、`mz_Nm`。启用滤波时追加六个同名带 `filtered_` 前缀的列，以及 `filter`、`window_samples`、`cutoff_hz` 和 `sample_rate_hz`（标称采样率）。不适用的参数留空。
- **JSONL** 每行包含 `timestamp_ns` 和 `modules`。每个模组保留槽位、原始合力、原始测点数组和两种换算系数。

双设备可在两个终端分别记录，也可运行 [双设备示例](examples/dual.py) 查看两路最新值和时间差。第一个参数为 PX6D 端口，第二个为 GEN4 端口。

```bash
python examples/dual.py /dev/ttyACM0 /dev/ttyACM1
```

`timestamp_ns` 取自主机解析数据时的 `time.monotonic_ns()`，可用于同一台电脑本次开机期间的数据对齐。它受 USB 缓冲和调度影响，不代表硬件同步采样时间。

## 常见问题

**Linux 报错 Permission denied**

在桌面终端以普通用户运行 `paxini gui`，选择串口，点击 **授权串口**。界面调用系统的 `pkexec` 和 `setfacl`，只给当前用户添加所选 USB 串口的读写权限。密码由系统认证窗口处理。支持 `/dev/ttyACM*`、`/dev/ttyUSB*` 及其 `/dev/serial/by-id/`、`by-path/` 别名。请在认证期间保持设备连接。关闭界面后权限仍可供 CLI 和 Python 使用，重新插拔或重启后可能需要刷新串口并重新授权。

没有图形认证服务时，也可在终端执行 `sudo setfacl -m "u:$USER:rw" /dev/ttyACM0`，请替换为实际端口。长期使用时可通过 `ls -l /dev/ttyACM0` 检查设备所属组。若属于 `dialout`，可执行 `sudo usermod -aG dialout "$USER"` 后注销并重新登录。该组通常允许访问本机多个串口。

**如何判断丢帧和采样频率？**

连续采集时，`get_status()` 中的 `dropped` 统计本机队列溢出，`invalid` 统计无效帧。`get_frequency()` 估算主机接收频率。双路各 135 个测点的 GEN4 高速板曾实测约 90.75 Hz，夹爪模组标称内部刷新率为 83.3 Hz。收到一帧不保证有一次新的物理测量。

**只想获取最新值，或需要修改配置？**

- `read()` 按顺序消费队列。只取最新值时可将 `queue_size` 设为 1，使用 `get_latest(max_age=0.1)`。没有足够新的数据时返回 `None`。
- 先退出 `streaming()` 再查询或修改配置。连接时不会自动清零。仅在设备空载、稳定且确认固件支持时调用 `zero(confirm=True)`，GEN4 清零会作用于整块板。

## 开发与测试

在 Linux 上按源码安装后运行以下命令。测试使用伪终端，不需要连接硬件。

```bash
python -m unittest discover -s tests -v
```

| 目录 | 内容 |
| --- | --- |
| [src/px6d](src/px6d/) | USB 驱动、六维力帧和协议选择 |
| [src/gen4](src/gen4/) | 高速板寄存器、阵列解码和坐标表读取 |
| [src/cli](src/cli/) | 命令行、端口选择和文件记录 |
| [src/gui](src/gui/) | 可选 Qt 监视器、实时绘图和演示数据 |
| [tests](tests/) | 协议、串口会话、CLI 与导入兼容性测试 |

提交问题时请附设备型号、固件版本、操作系统、Python 版本、复现命令和报错信息。分享串口列表前请隐去设备序列号。

## 免责声明

本 SDK 由第三方独立开发，非 PaXini 官方产品。测试仅覆盖部分设备型号和固件版本。使用前请核对设备型号、固件版本和通信参数，并自行评估 SDK 是否适合你的应用。

执行硬件调零前，请确认传感器空载且读数稳定。**GEN4 硬件调零会影响整块高速通信板上的所有模组**，请逐一检查。

本项目按 [MIT 许可证](LICENSE) 原样提供，不提供任何明示或暗示的担保。

## 致谢

感谢 [PaXini](https://www.paxini.com/) 提供通信协议、技术文档和通信例程，为本项目的开发提供了参考。

## 许可证

本项目的原创代码采用 [MIT 许可证](LICENSE)，允许商用、修改和再分发。分发软件副本或其实质性部分时，请保留版权声明和许可声明。

pySerial、PySide6 等第三方依赖以及厂商提供的资料和例程仍适用各自的许可条款。
