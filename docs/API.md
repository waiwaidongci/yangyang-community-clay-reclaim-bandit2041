# HTTP 接口

| 方法 | 路径 | 响应 |
| --- | --- | --- |
| GET | /health | 数据库就绪状态与 WAL 模式 |
| GET | /v1/actions | 可执行的业务动作名 |
| POST | /v1/actions/{action} | 执行 JSON 对象并返回 result 及 replayed |
| GET | /v1/audit?limit=25 | 最近已提交动作，limit 可取 1–100 |

POST 请求使用 application/json 和固定 Content-Length，最多 256 KiB。错误返回
`{"error":{"code":"…","message":"…"}}`。400 表示请求格式错误，404 表示路由或动作
不存在，409 表示状态冲突，422 表示业务参数非法，503 表示暂时不可用。

只有明确声明可重放的动作才使用 Idempotency-Key。业务读取始终重新读取状态或权限。
审计接口只返回动作、时间和输入摘要。

## 三班轮试动作

| 动作 | 作用 |
| --- | --- |
| `stage-rotation-roster` | 按名册期号排定连续三班：参试工房、各班起止时刻、各班准许的试用搭配，并在抽签前固定整张轮班表与最忙交接人数、平均人次（准确分数）。可重放。 |
| `draw-rotation-opening` | 从头班搭配中等概率抽一种（与工房是否送泥无关），中末班随表锁定；每期只能抽一次。 |
| `read-rotation-schedule` | 按期号回读整张轮班表、抽中的头班与三班搭配及成本口径。 |
| `read-rotation-assignment` | 按 `term`、`workshop`、`at` 回读该工房在该时刻所属班次与选法（`trial`/`regular`），只读、不换班、不记车。 |

排班硬约束：工房 1–12 家；三班搭配数相同、每班 1–8 种、班内互不重复且不重样；
三班时刻首尾相接（下一班起点等于上一班终点）；同一家工房三班内至多换一次选法
（成员序列必须单调）。无法满足时返回 409 `rotation_infeasible`，不得开试。

成本在抽签前就算好并随表固定：

- `metrics.peak_foremen`：最忙一次交接至少要备的师傅数，对所有等概率头班取最大值。
- `metrics.average_worker_trips`：平均每期付费人次，分子/分母分数表示，分母为头班搭配数。
- 服务优先保住师傅人数的最低数，再在所有达标排法里挑平均人次最少的；
  `decision` 给出该取舍，`alternative` 给出反向优先时的对比与差额。

`recommend-reclaim-bin` 可选带 `trial_term` 与 `workshop`：服务按期号名册把该工房
该时刻归到固定班次与选法。试用选法恒开启低使用探索项，常规选法仍受 `holdout_bp`
门控；过秤、停桶与幂等回执规矩不变。回执新增 `selection_method`、`rotation_term`、
`rotation_shift`、`trial_workshops` 字段，换回执号也不改变同班同家的选法。
晚到检验仍按原回执的班次、选法和桶号归因（见 `record-clay-inspection` 时间窗）。
