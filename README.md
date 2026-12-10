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

演练使用临时站目录。进程夹具订阅 `Station.probe(kind, size)`，kind 为 `receipt` 或 `compact`。通知发生在第一页前2048字节实际写入并同步之后、其余字节写入之前。回调可阻塞以重现设备暂停。输出中的 `old`、`live`、`reopened`、`after_late` 和 `continued` 均从公开读单取得。清单的 demo 提供现场观察，verify 汇总业务裁决的退出码。
