# 野外复判卷

每台站使用自己的目录和唯一的正整数站号。站之间传递 `bytes`，发站可在投递前关机。同一个站内可以由多个线程共用一个打开的 Station。一次强停指写库进程被终止，介质仍保留在原目录。

```python
from fieldlog import Station

with Station('station-a', 1) as a:
    first = a.sheet()
    envelope = a.revise(first, 7, (10, 16))
with Station('camp', 3) as camp:
    camp.receive(envelope)
    print(camp.sheet().rows(7))  # [(1, 1, 10, 16, 6)]
    camp.compact()
```

`sheet()` 打开读单，可留到以后读取或作为本站复判依据。`rows(point)` 返回独立列表，每行依次为站号、站内流水号、第一样点、第二样点和振幅。`revise(sheet, point, samples)` 确认本站的一份复判并返回整份可投递字节。`receive(envelope)` 返回时收件已确认，重复投递也可以返回。`compact()` 整理已确认收件。不同站点不共用内存、目录或配套文件。

从仓库根运行 `python3 -m unittest discover -s tests -v` 检查日常链路。`python3 -m fieldlog.demo` 观察两种判读历史及原目录重开结果，附加 `--check` 可据读数裁决退出。`python3 -m fieldlog.window` 检查长班次的末卷传输。电台按收件人取得的完整字节串计费，4秒窗口容纳4096字节。传输时间按净速率折算。

## 关站交接导出

交班时把指定测点的读单冻结成可交给无站库接班机的交接号：

```python
ticket = station.freeze_export([7, 3, 11])          # 至多 4096 个互异合法测点号
page, after = station.export_page(ticket, None, 128)
while after is not None:
    page, after = station.export_page(ticket, after, 128)
# page 为按测点升序的 [(测点号, 原读单行列表), ...]；空点返回 [] 且照样交
station.release_export(ticket)                      # 确认释放后该号不可用
```

- 每次冻结在 writer 临界区内取一份不可变读单快照并编码为 `exports/tickets/<号>.xhe`；同一交接的所有页只来自这一个时点，冻结写盘期间仍可 `revise`/`receive`/`compact`。
- `after` 是带目录密钥签名的不透明凭据，内嵌交接号与页起点：同一凭据、同一 `limit` 可反复取回同一页；重开同一目录后旧凭据仍得原页；把甲交接的凭据用于乙交接、篡改凭据或传入非法 `limit`/测点表都抛 `ValueError`；未知或已释放交接号抛 `KeyError`。
- 登记表 `exports/catalog.json` 原子替换；交接件先写 `<号>.xhe.part`，写完同步后原子改名再登记。强停发生在半写时，重开 `Station` 会清扫 `.part` 与未登记孤儿件，只保留完整交接；已返回交接号的页全部可读，`receipts.wal`/`survey.ckp` 的收卷结果不受影响。
- 交接半写沿用 `Station.probe(kind, size)` 观察：`kind == 'export'` 时回调在首 2048 字节写入并同步之后、其余字节写入之前触发，`size == 2048`。
- 规模口径（4096 测点各 4 条曲线、保留 12 次交接、相邻仅 64 点变化）下，12 份完整快照的交接目录增量约 2.1 MiB（上限 8 MiB）；`export_page(..., None, 128)` 只定位解码本页，tracemalloc 测得新增峰值堆约 85 KiB（上限 1 MiB）。

`python3 -m fieldlog.handover` 现场演示分页、空点、凭据跨重开、SIGKILL 半写恢复、错号凭据拒绝、释放隔离、冻结与收卷/整理重叠的时点一致性及上述资源口径；附加 `--check` 逐项裁决并以退出码传播失败（`verify.py` 已把它与全部 unittest 串入本地核验）。

演练使用临时站目录。进程夹具订阅 `Station.probe(kind, size)`，kind 为 `receipt` 或 `compact`。通知发生在第一页前2048字节实际写入并同步之后、其余字节写入之前。回调可阻塞以重现设备暂停。输出中的 `old`、`live`、`reopened`、`after_late` 和 `continued` 均从公开读单取得。清单的 demo 提供现场观察，verify 汇总业务裁决的退出码。
