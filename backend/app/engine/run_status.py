"""run 状态写入的唯一口径：暂停位优先。

「运行中不能改图、暂停后可以改」的锁靠 run.status 表达，所以除了 pause/resume
两个接口，其他地方改 run.status 一律走这里：只更新、不覆盖 paused。

为什么要用带条件的 UPDATE 而不是先读再写：编排器的批次收尾、会议线程、确认点
创建各自持有一个 session，读到的 run 对象可能是暂停之前加载的旧值。先 `if
run.status != "paused"` 再赋值，两条写会交错（读旧值 → 暂停落库 → 写回
waiting_human），暂停就丢了。条件 UPDATE 把判断交给数据库，只有一行 SQL。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.db.models import Run

TERMINAL = ("finished", "failed", "stopped")


def set_run_status(
    s: Session,
    run_id: str,
    status: str,
    *,
    error: str | None = None,
    keep_paused: bool = True,
) -> bool:
    """把 run 改成 status；run 已处于 paused 时默认不动，返回是否真的写了。

    终止态（finished/failed/stopped）永远可以写：暂停不该挡住运行结束。
    """
    values: dict[str, object] = {"status": status}
    if error is not None:
        values["error"] = error
    if status == "running" and error is None:
        values["error"] = None
    query = s.query(Run).filter(Run.id == run_id)
    if keep_paused and status not in TERMINAL:
        query = query.filter(Run.status != "paused")
    return bool(query.update(values, synchronize_session=False))
