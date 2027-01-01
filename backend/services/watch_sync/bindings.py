"""绑定生命周期，调用方持有同步锁和数据库写事务。"""

from sqlalchemy import update

from ...db.watch import Binding, Job, Server


def detach(s, binding, keep_jelly=False):
    jobs = update(Job).where(Job.binding == binding.id)
    s.execute(jobs.values(data={}, item=""))
    s.execute(
        jobs.where(Job.status.in_(("queued", "retry", "running", "pending", "blocked")))
        .values(status="cancelled")
    )
    server = s.get(Server, 1)
    if server:
        server.events = [e for e in server.events if e["user"] != binding.jelly]
    s.delete(binding)
    s.flush()
    if keep_jelly:
        s.add(Binding(
            mam_user_id=binding.mam_user_id,
            jelly=binding.jelly,
            name=binding.name.split(" → ")[0],
            policy=binding.policy,
            status="pending",
        ))
