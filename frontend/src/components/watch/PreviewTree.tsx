import { useState } from 'react';
import { watch, report, panel, type Preview } from '@/api/watch';
import { Button } from '@/components/ui/button';
export function PreviewTree({
  data,
  id,
  done,
}: {
  data: Preview;
  id: string;
  done: () => void;
}) {
  const [selected, set] = useState<number[]>([]),
    [busy, loading] = useState(false);
  const rows = data.rows.map((r, i) => ({
    ...r,
    i,
    enabled: ['标记已看', '加入在看并标记', '取消已看', '作品看过'].includes(
      r.action,
    ),
  }));
  function toggle(list: typeof rows, label: string) {
    const ids = list.filter((r) => r.enabled).map((r) => r.i);
    const all = ids.every((i) => selected.includes(i));
    return (
      <label>
        <input
          type="checkbox"
          disabled={!ids.length}
          checked={!!ids.length && all}
          onChange={() =>
            set(
              all
                ? selected.filter((i) => !ids.includes(i))
                : [...new Set([...selected, ...ids])],
            )
          }
        />{' '}
        {label}
      </label>
    );
  }
  return (
    <section className={panel}>
      <div className="flex gap-3 items-center">
        {toggle(rows, '全部 ' + rows.length + ' 项')}
        <Button
          variant="ghost"
          onClick={() =>
            set(
              rows
                .filter((r) => r.enabled && !selected.includes(r.i))
                .map((r) => r.i),
            )
          }
        >
          反选
        </Button>
      </div>
      {Object.entries(groupBy(rows, (r) => r.library)).map(
        ([library, list]) => (
          <div key={library}>
            {toggle(list!, '媒体库 ' + library.slice(0, 8))}
            {Object.entries(groupBy(list!, (r) => r.name)).map(
              ([name, episodes]) => (
                <div key={name} className="ml-5 my-3">
                  {toggle(episodes!, name)}
                  {episodes!.map((r) => (
                    <div
                      key={r.i}
                      className="ml-5 flex justify-between py-2 text-muted-foreground"
                    >
                      {toggle(
                        [r],
                        r.title + ' · ' + (r.target?.join('/') ?? '无目标'),
                      )}
                      <span>{r.action}{r.reason && ` · ${r.reason}`}</span>
                    </div>
                  ))}
                </div>
              ),
            )}
          </div>
        ),
      )}
      <Button
        disabled={busy || !selected.length}
        onClick={async () => {
          try {
            loading(true);
            await watch('previews/' + id + '/apply', 'POST', selected);
            done();
          } catch (e) {
            report(e);
          } finally {
            loading(false);
          }
        }}
      >
        同步选中项 ({selected.length})
      </Button>
    </section>
  );
}

function groupBy<T>(items: T[], key: (row: T) => string) {
  const groups: Record<string, T[]> = Object.create(null);
  for (const item of items) (groups[key(item)] ??= []).push(item);
  return groups;
}
