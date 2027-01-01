import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { field, panel, report, watch } from '@/api/watch';
import { Button } from '@/components/ui/button';

type Entry = { path: string; version: string; ids: (number | string)[]; episode: boolean; movie: boolean };
type Summary = { updated: number; complete: number; skipped: number; failed: number; issues: { path: string; reason: string }[] };

export function NfoPanel({ initial }: { initial: string }) {
  const [query, setQuery] = useState(initial);
  const [rows, setRows] = useState<Entry[]>([]);
  const [offset, setOffset] = useState(0);
  const [busy, setBusy] = useState(false);
  const [summary, setSummary] = useState<Summary>();

  async function search(start: number) {
    setBusy(true);
    try {
      setRows(await watch<Entry[]>('nfo?query=' + encodeURIComponent(query.trim()) + '&offset=' + start));
      setOffset(start);
    } catch (e) { report(e); }
    finally { setBusy(false); }
  }
  useEffect(() => { void search(0); }, []);

  async function backfill() {
    if (!confirm('扫描全部 RSS、番剧硬链接和电影目录，为已有 NFO 补写缺失的 MAM ID。保留已有 ID，跳过冲突。继续？')) return;
    setBusy(true);
    setSummary(undefined);
    try {
      setSummary(await watch<Summary>('nfo/backfill', 'POST'));
      await search(0);
    } catch (e) { report(e); }
    finally { setBusy(false); }
  }

  async function edit(row: Entry) {
    const count = row.episode || row.movie ? 2 : 1;
    const raw = prompt(row.path + '\n多章节示例 123456/m111111+111112\n输入 Bangumi ' + (row.movie ? '条目 ID/章节 ID，确无章节时可只填条目 ID' : row.episode ? '条目 ID/章节 ID' : '条目 ID'),
      row.ids.slice(0, count).map(id => id || '').join('/'));
    if (raw === null) return;
    const ids = raw.split('/').map(x => x.trim());
    if ((ids.length !== count && !(row.movie && ids.length === 1 && !row.ids[1])) || ids.flatMap((x, i) => i === 1 && /^m[0-9]+(?:\+[0-9]+)+$/.test(x) ? x.slice(1).split("+") : [x]).some(x => !/^[1-9]\d*$/.test(x) || !Number.isSafeInteger(Number(x)))) {
      toast.error('请输入有效的正整数 ID');
      return;
    }
    if (!confirm('确认写入 ' + row.path + '？\n新 ID 为 ' + ids.join('/') + '，对所有账号生效。')) return;
    setBusy(true);
    try {
      await watch('nfo/correct', 'POST', {
        path: row.path, version: row.version, subject: Number(ids[0]), episode: ids[1] ?? 0,
      });
      toast.success('已写入，请在 Jellyfin 刷新该项目的元数据');
      await search(offset);
    } catch (e) { report(e); }
    finally { setBusy(false); }
  }

  return <section className={panel + ' space-y-4'}>
    <h3 className="font-semibold">本地 NFO · Bangumi 标识</h3>
    <p>补写会扫描全部媒体目录，搜索条件仅用于查找文件。电影优先使用已有映射，否则只自动补写唯一正片。写入后请确认 Jellyfin 项目已解锁，选择「搜索缺少的元数据」，再重新预览。</p>
    <div className="flex flex-wrap gap-2">
      <input className={field + ' max-w-md'} placeholder="文件名或目录" value={query}
        onChange={e => setQuery(e.target.value)} onKeyDown={e => { if (e.key === 'Enter' && !busy) void search(0); }} />
      <Button disabled={busy} onClick={() => search(0)}>查找</Button>
      <Button disabled={busy} variant="outline" onClick={backfill}>批量补写 ID</Button>
    </div>
    {summary && <p>已补写 {summary.updated} · 已完整 {summary.complete} · 跳过 {summary.skipped} · 失败 {summary.failed}。详情见后端日志。</p>}
    {!!summary?.issues?.length && <details>
      <summary>查看跳过原因（最多 50 条）</summary>
      {summary.issues.map(issue => <p className="break-all" key={issue.path}>{issue.path} · {issue.reason}</p>)}
    </details>}
    {busy ? <p>处理中…</p> : !rows.length && <p>未找到可编辑的 NFO，请检查搜索条件和媒体目录挂载。</p>}
    {rows.slice(0, 50).map(row => <div key={row.path} className="flex items-center gap-3 border-t pt-3">
      <div className="flex-1 break-all">{row.path}
        <p className="text-muted-foreground">条目 {row.ids[0] || '缺失'}{(row.episode || row.movie) && ' · 章节 ' + (row.ids[1] || '缺失')}</p>
      </div>
      <Button variant="outline" disabled={busy} onClick={() => edit(row)}>修正 ID</Button>
    </div>)}
    <div className="flex gap-2">
      <Button disabled={busy || !offset} variant="outline" onClick={() => search(offset - 50)}>上一页</Button>
      <Button disabled={busy || rows.length <= 50} variant="outline" onClick={() => search(offset + 50)}>下一页</Button>
    </div>
  </section>;
}
