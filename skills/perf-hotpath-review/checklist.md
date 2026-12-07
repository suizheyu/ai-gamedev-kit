# 热路径体检表

对每条热路径填一行（或拆多行）。严重度：P0 会拖死当前验收规模 / P1 高峰明显 / P2 余量优化。

| 位置（文件+函数） | 频率 | 规模粗算 | 严重度 | 根因类型 | 改法（一招） | 本轮 |
|-------------------|------|----------|--------|----------|--------------|------|
| | 每帧/每蜂/事件 | 例 60×100→… | P0/P1/P2 | 见下 | | 做/不做 |

## 根因类型

| 类型 | 典型信号 |
|------|----------|
| 全表扫 | `pairs` 索引答「有几个」、Pick 全园无缓存 |
| 深拷 | 热路径 `deepCopy` / `collectPlantedFlowers` |
| 场景扫 | `GetDescendants`、无缓存找地块 Part |
| Heartbeat 轮询 | Idle 每帧 `ShouldAuto*`、关着也跑 |
| 复制流量 | 种植每株推全量 `PLAYER_DATA`、服端出模复制 |
| Attribute 风暴 | 卸蜜预览每段写墙格 ATTR/Transparency |
| UI 过刷 | 一条 sync 刷多处红点；关着仍 rebuild |
| 无剧本钉死 | 客机只跟稀疏 TRANSFORM；CAST 晚到整只不动 |
| 采样位姿当协议 | 每帧/高频脏采样 CFrame 当下行主通道；Combat 仍靠 TRANSFORM 养飞 |
| 等包才起步 | 位移/转向绑在收包或特效 Start 成功之后；高延迟直接定住或瞬移 |

## 规模粗算提示

- 每帧 × N 蜂：`60Hz × 60 ≈ 3600/s` 次调用量级
- 每帧 × N 花深拷：极易 P0
- 事件 × 名额：通常可接受；事件里再全表扫则升级

## 常见正确模式（对照）

- 计数：字段增量 ±1，进服/Rebuild 全量校准
- 抽蜜：占用表，10Hz 只扫占用中的花
- 派活：成熟/产蜜过 0/卸完/回 Idle 唤醒，禁止 Idle 每帧问
- 坐标：ForageIndex / 模板偏移缓存，飞行中不 `GetPivot` 花模
- 同步：Plan/`t0` 意图包；Attribute 仅阶段跳变；TRANSFORM 仅校正
- 客机：脏集分帧；重建不重入队已有模；晚到按 `t0` 追赶
- 战斗：CAST/Chase/击退与采蜜同一表现模型（见 [combat-transfer.md](combat-transfer.md)）
- UI：按 key 分流；`Visible==false` 直接 return
- 表现细节：先规模评估再加转向/出入巢；禁为丝滑引入每蜂 Heartbeat/Tween