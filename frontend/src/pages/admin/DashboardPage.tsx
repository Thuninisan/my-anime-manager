import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { apiFetch } from '@/api/client';
import { watch, type Overview } from '@/api/watch';
import { adminGroups } from '@/components/layout/navigation';
import { Button } from '@/components/ui/button';

export default function DashboardPage() {
  const [overview, setOverview] = useState<Overview>();
  const [version, setVersion] = useState('');
  const [error, setError] = useState('');
  const [revision, refresh] = useState(0);
  useEffect(() => {
    let live = true;
    watch<Overview>('overview?manage=true').then(data => {
      if (live) setOverview(data);
    }).catch(e => { if (live) setError(e.message); });
    apiFetch<{ version: string }>('/api/version').then(data => {
      if (live) setVersion(data.version);
    }).catch(e => {
      console.warn('读取控制台应用版本失败', e);
      if (live) setVersion('读取失败');
    });
    return () => { live = false; };
  }, [revision]);

  const counts = overview?.counts ?? {};
  const metrics = [
    ['排队与处理中', (counts.queued || 0) + (counts.running || 0) + (counts.retry || 0)],
    ['待处理', counts.pending || 0],
    ['失败与阻塞', (counts.failed || 0) + (counts.blocked || 0)],
    ['授权已过期', overview?.expired],
  ];
  return <>
    <section className="rounded-2xl border bg-card p-6 shadow-sm space-y-5">
      <div className="flex items-center justify-between gap-4">
        <div>
          <h2 className="text-xl font-bold">全站观看同步</h2>
          <p className="mt-1 text-sm text-muted-foreground">所有用户的任务与授权情况</p>
        </div>
        <Button variant="outline" onClick={() => {
          setOverview(undefined);
          setError('');
          setVersion('');
          refresh(n => n + 1);
        }}>刷新</Button>
      </div>
      {error ? <p role="alert" className="text-destructive">读取同步概览失败，{error}</p> :
        <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
          {metrics.map(([title, value], index) => <div key={title} className="rounded-xl bg-muted/50 p-4">
            <div className="text-sm text-muted-foreground">{title}</div>
            <div className={'mt-2 text-3xl font-semibold tabular-nums ' + (index > 1 && value ? 'text-destructive' : 'text-primary')}>
              {overview ? value : '—'}
            </div>
          </div>)}
        </div>}
      {overview && !overview.server_configured &&
        <Link className="text-sm text-primary underline" to="/admin/connections/jellyfin">配置 Jellyfin 与 Webhook</Link>}
    </section>
    {adminGroups.map(group => <section key={group.title}>
      <h3 className="font-bold mb-3">{group.title}</h3>
      <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-3">
        {group.pages.map(({ path, title, description, Icon }) =>
          <Link key={path} to={path} className="flex gap-4 items-center rounded-xl bg-card border p-5 shadow-sm hover:border-primary/60 transition-colors">
            <span className="rounded-xl p-3 bg-primary/10 text-primary"><Icon /></span>
            <div><h4 className="font-semibold">{title}</h4>
              <p className="mt-1 text-xs text-muted-foreground">{description}</p>
            </div>
          </Link>)}
      </div>
    </section>)}
    <Link className="text-xs text-muted-foreground hover:text-primary" to="/admin/updates">当前版本 {version || '…'}</Link>
  </>;
}
