# lean-rosbag

[English](README.md) · [记录格式](FORMAT.md) · [LeanFactory](https://github.com/shencebebetterme/LeanFactory/blob/main/PROJECTS.md#lean-rosbag)

**如果迁移前后的消息、时间戳和世界坐标全部一致，为什么还要检查回放顺序？** 在[这次实际回放](examples/bad.json)中，前传感器的第 6 条消息用了第 **1** 条变换，本该使用第 **5** 条。两次计算都得到 **(12, 3, 1)**。将输入点的 x 坐标增加 1，误差就变成了 2。Lean 在两次实验中都能找出错误的依赖关系。

本项目用于检查 SQLite 格式的 rosbag2 记录与 ROS 2 MCAP 文件中的短时间窗口。仓库提供可复现的存储实验、从本地文件提取证据的工具，以及写出新 MCAP 文件并证明修复前后关系的工具。测试数据全部由程序合成，整个流程不连接机器人，也不发送控制指令。

## 先看五组结果

安装项目指定的 Lean 4.35 工具链和 Python 3.10 或更高版本即可离线验证。Lean 只依赖标准库。

```sh
lake build
python3 -S scripts/verify.py examples/baseline.json
python3 -S scripts/verify.py examples/good.json
python3 -S scripts/verify.py examples/alternate.json

# 以下两条命令都应返回 1，表示内核已经核验违规证明
python3 -S scripts/verify.py examples/bad.json
python3 -S scripts/verify.py examples/drift.json
```

| 实验 | 时间戳之后的索引列 | 第 5–7 行的到达次序 | 第 6 行使用的变换 | 预期 x / 实际 x | 退出码 |
|---|---|---|---:|---:|---:|
| [时间戳各不相同](examples/baseline.json) | 话题编号升序 | 5, 6, 7 | 5 | 12 / 12 | 0 |
| [原始索引](examples/good.json) | 无 | 5, 6, 7 | 5 | 12 / 12 | 0 |
| [独立事件换序](examples/alternate.json) | 话题编号降序 | 5, 7, 6 | 5 | 12 / 12 | 0 |
| [误用旧变换](examples/bad.json) | 话题编号升序 | 6, 7, 5 | 1 | 12 / 12 | 1 |
| [输入 x 增加 1](examples/drift.json) | 话题编号升序 | 6, 7, 5 | 1 | 11 / 13 | 1 |

中间三组实验的源记录完全相同，包含 8 条消息和 560 字节的 CDR 负载。三组输出按点编号对齐后，5 个世界坐标全部相同。比较原始索引和误用旧变换两组，甚至连世界坐标的顺序、接收时间序列、变换消息子序列和点消息子序列也都相同。[对照证明](tests/observations.lean.in)表明，仅凭这些信息和完整的源记录，任何判定函数都无法准确区分所有合规与违规的回放。

## 旧变换是怎样被选中的

这个应用对每个传感器使用最近一次收到的、将传感器坐标转换到 `map` 坐标系的变换。源端约定按 SQLite 的 `(messages.timestamp, messages.id)` 排序。转换程序把源行号写入 [MCAP 的 sequence 字段](https://mcap.dev/spec#message-op0x05)。全局行号和时间戳相同时的先后关系，都是本项目明确规定的应用约束。

在接收时刻 **1700000000000000105 纳秒**，源端依次记录了三条消息。

| 行号 | 话题 | 含义 |
|---:|---|---|
| 5 | `/tf` | 更新前传感器的变换。原来只平移 (10, 0, 0)，更新后先绕 Z 轴旋转 180°，再平移 (14, 6, 0)。 |
| 6 | `/lidar_front/points` | 前传感器的点 (2, 3, 1)，应使用第 5 行的变换。 |
| 7 | `/lidar_rear/points` | 后传感器的点，依赖第 2 行，与本次前传感器更新无关。 |

[固定版本的 rosbags 查询](https://gitlab.com/ternaris/rosbags/-/blob/v0.11.11/src/rosbags/rosbag2/storage_sqlite3.py#L365-395)按时间戳排序。[SQLite 对所有排序键均相同的行不保证次序](https://sqlite.org/lang_select.html#orderby)。实验仅在新建的临时数据库里更换索引，转换程序把读取器实际返回的顺序写入 MCAP。当话题编号参与排序，点 6 就可能先于更新 5 到达。这一现象揭示了转换程序对同一时刻消息顺序的错误假设。[rosbag2 的同时间戳回放问题报告](https://github.com/ros2/rosbag2/issues/2173)是相关背景，本仓库开展的是独立实验。

对第 6 行，旧变换算出 (10 + 2, 3, 1)，新变换算出 (14 − 2, 6 − 3, 1)。结果相同掩盖了变换来源的差异。第 7 行则可以在前传感器事件之间自由移动。

## 生成并复验证书

```sh
work=$(mktemp -d)
python3 -S scripts/verify.py examples/good.json --write "$work/Good.lean"
python3 -S scripts/verify.py examples/good.json --verify "$work/Good.lean"
# 违规证明在生成和复验时均返回 1
python3 -S scripts/verify.py examples/bad.json --write "$work/Bad.lean"
python3 -S scripts/verify.py examples/bad.json --verify "$work/Bad.lean"
```

退出码 0 表示合规，1 表示已经证明违规，2 表示输入、证书或工具错误。前两种情况下，`verified=true` 都表示内核复验成功。[验证器](scripts/verify.py)通过 SHA-256 绑定输入文件的原始字节，按本地代码重新生成有类型的 Lean 证明，并与传入的证书逐字节比较。只有重新生成的代码会交给 `--trust=0` 的 Lean 内核处理。文件摘要不提供采集方身份认证。

隐藏错误案例中，`transport`、`timely`、`consumerMatches`、`valuesMatch` 均为真。冲突列表明确给出 `point=6`、`expected=5`、`applied=1` 和两组世界坐标。若消息传输本身不符合约定，验证器会停止计算后续指标。[格式说明](FORMAT.md)列出了各个字段的含义和取值范围。

## 复现实验

[采集脚本](scripts/capture.py)使用 [rosbags 0.11.11](https://pypi.org/project/rosbags/0.11.11/) 和 ROS 2 Jazzy 的类型定义。源端通过 APSW 直接查询 SQLite，再由 rosbags 解码。另一条路径把 rosbag2 读取器的实际输出写进 [MCAP 1.7.0](https://pypi.org/project/mcap/1.7.0/)，随后由 [MCAP ROS 2 解码器](https://pypi.org/project/mcap-ros2-support/0.7.0/)读取。一个本地 NumPy 程序按消息到达顺序应用四元数旋转矩阵。安装依赖后，实验可在没有 ROS 环境的离线机器上运行。

```sh
python3.13 -m venv .venv
.venv/bin/python -m pip install --only-binary=:all: -r requirements.txt
work=$(mktemp -d)
.venv/bin/python scripts/capture.py "$work/fresh"
for name in baseline good alternate bad drift; do
  cmp "examples/$name.json" "$work/fresh/$name.json"
done
.venv/bin/python scripts/capture.py --keep "$work/run"
```

测试环境为 Linux x86-64、CPython 3.13.2 和 APSW 使用的 SQLite 3.55.0。查询计划的变化可能改变同时间戳消息的顺序，因此这里用逐字节对比做回归测试。[实际文件集成测试](tests/live.py)还使用 rosbags 的独立 MCAP 后端交叉读取同一批文件。

## 审核和修复本地文件

以下命令使用上一步保留的测试文件。自行接入时，请使用满足[转换约定](FORMAT.md)的可信本地输入。

```sh
bags="$work/run/bags"
.venv/bin/python scripts/capture.py --pair "$bags"/bad/*.db3 "$bags/bad.mcap" "$work/pair.json"
python3 -S scripts/verify.py "$work/pair.json"  # 预期退出码 1
.venv/bin/python scripts/repair.py "$bags"/bad/*.db3 "$bags/bad.mcap" "$work/fixed"
cmp examples/good.json "$work/fixed/after.json"
python3 -S scripts/verify.py "$work/fixed/after.json" --verify "$work/fixed/after.lean"
```

[修复工具](scripts/repair.py)要求传输证据完整、输入为带索引和统计信息的纯消息 MCAP、目标目录尚未创建。它从待修复的 MCAP 复制原始消息，按记录时间和源行号排序，保留时间戳和负载。工具重新读取新文件，核验修复前后的记录，再核验一份[关联排序与实际读回结果的证明](ROSBag/Repair.lean)。全部通过后，才在新目录输出 `restored.mcap`、前后两组 JSON 和证书，以及联合证明 `repair.lean`。原文件保持不变。对坐标发生偏差的案例，修复后的 x 回到 11。若序号语义不同、源端缺少变换或负载不一致，应先排查这些问题。

## Lean 证明的范围

对于任意有类型的记录，[合规判定的可靠性与完备性](ROSBag/Policy.lean)保证可执行检查与 `Valid` 等价。对源端的每个点，两段历史中最近的同传感器前置变换必须相同，且变换的消息头时间不能晚于点的消息头时间。每一条实际输出都能追溯到唯一的源点和变换，坐标必须符合该变换。源行号必须唯一，回放必须保留消息多重集，接收时间不能倒退。

| 文件 | 其他结论 |
|---|---|
| [Wire](ROSBag/Wire.lean) | 在 Lean 中重新编码支持的 CDR 消息。`bits_exact` 证明范围内的整数坐标可从模型生成的 binary64 位模式精确恢复。 |
| [Association](ROSBag/Association.lean) | 反向查找等价于存在一个区间，区间内没有同传感器的新变换。`world_collision` 刻画所有能掩盖此类更新的点。 |
| [Audit](ROSBag/Audit.lean) | `diagnostic_iff` 给出完整判定条件。`conservation` 证明含变换编号的输出守恒。`swap_independent` 证明不同传感器的同时间戳相邻事件可以交换。 |
| [Repair](ROSBag/Repair.lean) | 对完整的回放按时间和源行号排序可恢复源序列。若源变换存在且时间有效，重新计算并匹配的消费结果满足合规条件。 |

运行 `scripts/check.sh` 完成离线验证，或运行 `PYTHON=.venv/bin/python scripts/check.sh --framework` 完成全部集成测试。覆盖三个同时间戳事件的全部六种排列、额外 23 组违规输入、包数和数值边界、证书篡改、公理审计及两次端到端修复。

**适用边界。** Lean 验证提交的记录。文件提取、话题检查、证据完整性和采集程序的忠实性仍需信任。模型只覆盖直接变换、整数坐标及两种精确姿态。通用 CDR、tf2 树的插值、DDS 调度、传感器精度、整个文件的等价性与物理安全均不在本证明范围内。
