import { BindingSetup } from '@/components/watch/BindingSetup';
import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { toast } from 'sonner';
import {
  watch,
  report,
  panel,
  field,
  type Binding,
  type Job,
  type Overview,
  type Preview,
} from '@/api/watch';
import { Button } from '@/components/ui/button';
import { BindingDialog } from '@/components/watch/BindingDialog';
import { PreviewTree } from '@/components/watch/PreviewTree';
type Mapping = { path: string; targets: number[][] };
export default function WatchSyncPage({ manage = false }: { manage?: boolean }) {
  const tabs = ['概览', '账号绑定', '历史记录', '待处理', '同步预览', '手动映射'];
  const [mappings, setMappings] = useState<Mapping[]>([]);
  const navigate = useNavigate();
  const [tab, select] = useState(0),
    [page, setPage] = useState(0),
    [version, refresh] = useState(0);
  const [bindings, setBindings] = useState<Binding[]>([]),
    [jobs, setJobs] = useState<Job[]>([]);
  const [overview, stats] = useState<Overview>({ expired: 0, counts: {}, server_configured: false });
  const [filter, choose] = useState(''),
    [status, setStatus] = useState('');
  const [dialog, open] = useState<{ binding?: Binding; reauth: boolean }>();
  const [preview, show] = useState<{ id: string; data: Preview }>();
  const [ready, configured] = useState<boolean>();
  useEffect(() => {
    let live = true;
    async function load() {
      const [b, o, h, maps] = await Promise.all([
        watch<Binding[]>('bindings?manage=' + manage),
        watch<Overview>('overview?manage=' + manage),
        watch<Job[]>(
          (tab === 3 ? 'pending' : 'history') +
            '?page=' +
            page +
            '&binding=' +
            filter +
            '&status=' +
            status + '&manage=' + manage,
        ),
        tab === 5 ? watch<Mapping[]>('mappings') : [],
      ]);
      if (live) {
        setMappings(maps);
        setBindings(b);
        stats(o);
        setJobs(
          h.map((job) =>
            Date.now() / 1000 - job.at >= 86400
              ? { ...job, run: undefined }
              : job,
          ),
        );
        configured(o.server_configured);
      }
    }
    load().catch(report);
    const timer = setInterval(() => load().catch(() => {}), 8000);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, [tab, page, filter, status, version, manage]);
  useEffect(() => () => open(undefined), []);
  function change(t: number) {
    select(t);
    setPage(0);
    setStatus('');
    choose('');
    show(undefined);
    setJobs([]);
  }
  async function mutate(path: string, method = 'POST', body?: unknown) {
    try {
      await watch(path, method, body);
      refresh((x) => x + 1);
      toast.success('操作成功');
      return true;
    } catch (e) {
      report(e);
      return false;
    }
  }
  async function scan(id: string, mode: string) {
    if (await mutate('bindings/' + id + '/previews?mode=' + mode)) {
      change(2);
      choose(id);
      toast.info('预览已排队，完成后点击查看结果');
    }
  }
  function fix(j: Job) {
    const raw = prompt(
      '所有账号共享。输入条目ID/章节ID，多章用英文逗号分隔。' +
        (j.movie ? '无章节电影用 0 作为章节 ID。' : ''),
    );
    if (raw)
      void mutate('pending/' + j.id + '/resolve', 'POST', {
        targets: raw.split(',').map((x) => x.split('/').map(Number)),
      });
  }
  const counts = overview.counts;
  return (
    <div className="space-y-5">
      <div className="flex justify-between items-center">
        <div>
          <h2 className="text-2xl text-primary font-bold">{manage ? '同步管理' : '观看同步'}</h2>
          <p className="text-muted-foreground text-sm mt-1">
            Jellyfin → Bangumi · 观看记录同步
          </p>
        </div>
        {manage && <Button
          variant="outline"
          onClick={() => navigate('/settings?tab=jellyfin')}
        >
          连接设置
        </Button>}
      </div>
      <div className="flex gap-4 border-b border-border overflow-x-auto">
        {tabs.map((name, i) => manage && i === 4 ? null : (
          <button
            key={name}
            onClick={() => change(i)}
            className={
              'cursor-pointer text-sm pb-3 font-medium border-b-2 ' +
              (tab === i
                ? 'border-primary text-primary'
                : 'border-transparent text-muted-foreground')
            }
          >
            {name}
            {i === 3 && counts.pending ? ' (' + counts.pending + ')' : ''}
          </button>
        ))}
      </div>
      {overview.expired > 0 && (
        <button
          className="text-destructive cursor-pointer"
          onClick={() => change(1)}
        >
          {overview.expired} 组授权失效，请由账号本人重新授权
        </button>
      )}
      {ready === false && (
        <div className={panel}>
          {manage ? '请先在连接设置中配置 Jellyfin 和 Webhook。' : '请联系管理员配置 Jellyfin 和 Webhook。'}
        </div>
      )}
      {tab === 0 && (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-4">
            {[
              [
                '有效绑定',
                bindings.filter((b) => b.status === 'active').length,
              ],
              [
                '排队与处理中',
                (counts.queued || 0) +
                  (counts.running || 0) +
                  (counts.retry || 0),
              ],
              ['成功任务', counts.succeeded || 0],
              ['失败与阻塞', (counts.failed || 0) + (counts.blocked || 0)],
            ].map(([name, n]) => (
              <div key={name} className={panel}>
                <span className="text-muted-foreground">{name}</span>
                <p className="text-3xl font-semibold">{n}</p>
              </div>
            ))}
          </div>
          <h3 className="font-semibold">最近任务</h3>
        </>
      )}
      {tab === 1 && (
        <>
          {ready && (manage || !bindings.length) && (
            <BindingSetup manage={manage} bindings={bindings} reload={() => refresh(x => x + 1)} />
          )}
          {bindings.map((b) => (
            <section className={panel} key={b.id}>
              <div className="flex justify-between">
                <strong>
                  {manage && (b.username ?? '未分配')}{manage && ' · '}{b.name}{b.bgm && ' · #' + b.bgm}
                </strong>
                <span>{b.status === 'pending' ? '待授权' : b.status}</span>
              </div>
              <p>
                {b.policy.libraries.length} 个媒体库 ·{' '}
                {b.policy.hours
                  ? '每 ' + b.policy.hours + ' 小时检查'
                  : '仅 Webhook'}
              </p>
              <div className="flex gap-2 flex-wrap">
                {!manage && <>
                  <Button variant="outline" onClick={() => open({ binding: b, reauth: false })}>
                    {b.policy.libraries.length ? '编辑策略' : '选择媒体库'}
                  </Button>
                  <Button disabled={!b.policy.libraries.length} onClick={() => open({ binding: b, reauth: true })}>
                    {b.bgm ? '更新授权' : '授权 Bangumi'}
                  </Button>
                  {['active', 'paused'].includes(b.status) && (
                    <Button variant="ghost" onClick={() =>
                      mutate('bindings/' + b.id, 'PATCH', { paused: b.status === 'active' })
                    }>{b.status === 'active' ? '暂停' : '恢复'}</Button>
                  )}
                  {b.bgm && <Button variant="ghost" onClick={() => {
                    if (confirm('取消未完成任务并解除 Bangumi 授权？将保留 Jellyfin、个人策略与历史。'))
                      void mutate('bindings/' + b.id + '/detach?keep_jelly=true');
                  }}>解除 Bangumi 授权</Button>}
                </>}
                <Button variant="ghost" className="text-destructive" onClick={() => {
                  if (confirm('确认完整解绑 ' + b.name + '？将清除凭证和个人策略，取消未完成任务，保留历史。'))
                    void mutate('bindings/' + b.id + '/detach');
                }}>完整解绑</Button>
              </div>
            </section>
          ))}
        </>
      )}
      {dialog && (
        <BindingDialog
          {...dialog}
          close={(id) => {
            open(undefined);
            refresh((x) => x + 1);
            if (id && confirm('是否预览全部已有观看记录？确认预览后还需选择要同步的项目。'))
              void scan(id, 'history');
          }}
        />
      )}
      {tab === 5 && <section className={panel}>
        <p>{manage ? '在待处理任务中修正映射，变更将对所有账号生效。' : '全局共享映射 · 只读'}</p>
        {!mappings.length && <p>暂无手动映射</p>}
        {mappings.map(m => <div key={m.path} className="break-all">
          {m.path} → {m.targets.map(t => t.join('/')).join('、')}
        </div>)}
      </section>}
      {tab >= 2 && tab <= 4 && (
        <div className="flex gap-3 items-center flex-wrap">
          <select
            className={field + ' max-w-xs'}
            value={filter}
            onChange={(e) => {
              choose(e.target.value);
              setPage(0);
              show(undefined);
            }}
          >
            <option value="">{tab === 4 ? '请选择绑定' : '全部绑定'}</option>
            {bindings.map((b) => (
              <option key={b.id} value={b.id}>
                {b.name}
              </option>
            ))}
          </select>
          {tab === 2 && (
            <select
              className={field + ' max-w-44'}
              value={status}
              onChange={(e) => {
                setStatus(e.target.value);
                setPage(0);
              }}
            >
              <option value="">全部状态</option>
              {Object.keys(counts).map((k) => (
                <option key={k}>{k}</option>
              ))}
            </select>
          )}
          {tab === 4 && (
            <>
              <Button
                disabled={!filter}
                onClick={() => scan(filter, 'history')}
              >
                预览历史
              </Button>
              <Button
                variant="outline"
                disabled={!filter}
                onClick={() => scan(filter, 'diff')}
              >
                检查差异
              </Button>
            </>
          )}
        </div>
      )}
      {tab === 4 && (
        <p className="text-sm text-muted-foreground">
          预览仅查询，不写入。结果保留 24 小时，可从历史记录打开。定期检查在
          账号绑定中按账号设置。
        </p>
      )}
      {preview && tab === 4 && (
        <PreviewTree key={preview.id} {...preview} done={() => change(2)} />
      )}
      {[0, 2, 3].includes(tab) && (
        <section className={panel}>
          {!jobs.length && <p className="text-muted-foreground">暂无任务</p>}
          {jobs.slice(0, tab === 0 ? 6 : 50).map((j) => (
            <div
              className="flex items-center justify-between gap-3 border-b border-border pb-3 last:border-0"
              key={j.id}
            >
              <div className="min-w-0">
                <strong>
                  {bindings.find((b) => b.id === j.binding)?.name ?? '已解绑'} ·{' '}
                  {j.kind}
                </strong>
                <p className="text-muted-foreground text-xs mt-1 break-all">
                  {new Date(j.at * 1000).toLocaleString()} · {j.path || j.item}{' '}
                  {j.detail}
                </p>
              </div>
              <span
                className={
                  j.status === 'failed'
                    ? 'text-destructive'
                    : 'text-muted-foreground'
                }
              >
                {j.status}
              </span>
              {manage && tab === 2 && ['succeeded', 'skipped', 'cancelled', 'failed'].includes(j.status) && (
                <Button variant="ghost" className="text-destructive" onClick={() => {
                  if (confirm('永久删除这条同步历史？')) void mutate('history/' + j.id, 'DELETE');
                }}>删除历史</Button>
              )}
              {manage && j.status === 'pending' && (
                <Button variant="outline" onClick={() => fix(j)}>
                  修正映射
                </Button>
              )}
              {!manage && bindings.some(b => b.id === j.binding) && ['failed', 'retry'].includes(j.status) && (
                <Button
                  variant="outline"
                  onClick={() => mutate('jobs/' + j.id + '/retry')}
                >
                  重试
                </Button>
              )}
              {!manage && j.run && (
                <Button
                  variant="outline"
                  onClick={async () => {
                    try {
                      const data = await watch<Preview>('previews/' + j.run);
                      if (['scheduled', 'applied'].includes(data.mode))
                        data.rows.forEach(
                          (r) => (r.action = '报告 · ' + r.action),
                        );
                      change(4);
                      choose(data.binding);
                      show({ id: j.run!, data });
                    } catch (e) {
                      report(e);
                    }
                  }}
                >
                  查看结果
                </Button>
              )}
            </div>
          ))}
          {tab !== 0 && (
            <div className="flex gap-2">
              <Button
                variant="ghost"
                disabled={!page}
                onClick={() => setPage(page - 1)}
              >
                上一页
              </Button>
              <Button
                variant="ghost"
                disabled={jobs.length < 50}
                onClick={() => setPage(page + 1)}
              >
                下一页
              </Button>
            </div>
          )}
        </section>
      )}
    </div>
  );
}
