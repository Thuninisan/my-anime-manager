import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { watch, field, panel, report } from '@/api/watch';
type Server = {
  url?: string;
  server?: string;
  paths?: Record<string, string>;
  allow?: string[];
  retention?: number;
  configured?: boolean;
  events?: {
    at: number;
    kind: string;
    user: string;
    item: string;
    bound: boolean;
  }[];
};
const template = JSON.stringify(
  Object.fromEntries(
    ['ServerId', 'UserId', 'ItemId', 'NotificationType', 'Played'].map((k) => [
      k,
      '{{' + k + '}}',
    ]),
  ),
  null,
  2,
);
export default function JellyfinPanel() {
  const [config, set] = useState<Server>({});
  const [key, setKey] = useState(''),
    [secret, show] = useState(''),
    [rules, paths] = useState('');
  const [busy, loading] = useState(false);
  function populate(c: Server) {
    set(c);
    paths(
      Object.entries(c.paths ?? {})
        .map((pair) => pair.join(' => '))
        .join('\n'),
    );
  }
  useEffect(() => {
    let live = true;
    watch<Server>('server')
      .then((c) => {
        if (live) populate(c);
      })
      .catch(report);
    return () => {
      live = false;
      setKey('');
      show('');
    };
  }, []);
  async function save() {
    loading(true);
    try {
      const pairs = rules
        .split('\n')
        .filter((x) => x.trim())
        .map((x) => x.split('=>').map((v) => v.trim()));
      if (
        pairs.some((p) => p.length !== 2) ||
        new Set(pairs.map((p) => p[0])).size !== pairs.length
      )
        throw Error('每行输入一组不重复的路径规则');
      const r = await watch<{ name: string }>('server', 'PATCH', {
        url: config.url,
        key,
        paths: Object.fromEntries(pairs),
        allow: config.allow?.map((x) => x.trim()).filter(Boolean),
        retention: config.retention,
      });
      setKey('');
      toast.success('已连接 ' + r.name);
      populate(await watch<Server>('server'));
    } catch (e) {
      report(e);
    } finally {
      loading(false);
    }
  }
  return (
    <div className="space-y-4">
      <section className={panel}>
        <h3 className="font-semibold text-base">Jellyfin · 服务器连接</h3>
        <label className="block">
          服务器地址
          <input
            className={field}
            value={config.url ?? ''}
            placeholder="http://jellyfin:8096"
            onChange={(e) => set({ ...config, url: e.target.value })}
          />
        </label>
        <label className="block">
          API Key
          <input
            type="password"
            autoComplete="new-password"
            className={field}
            value={key}
            placeholder={config.server ? '留空保留原密钥' : 'Jellyfin API Key'}
            onChange={(e) => setKey(e.target.value)}
          />
        </label>
        <label className="block">
          路径映射 · Jellyfin → MAM
          <textarea
            className={field}
            placeholder="/data/anime => /media/anime"
            value={rules}
            onChange={(e) => paths(e.target.value)}
          />
        </label>
        <label className="block">
          Webhook 来源 IP / CIDR · 逗号分隔，留空关闭
          <input
            className={field}
            value={config.allow?.join(',') ?? ''}
            onChange={(e) =>
              set({ ...config, allow: e.target.value.split(',') })
            }
          />
        </label>
        <label className="block">
          历史保留天数 · 0 为永久
          <input
            className={field}
            type="number"
            min={0}
            value={config.retention ?? 90}
            onChange={(e) => set({ ...config, retention: +e.target.value })}
          />
        </label>
        <Button disabled={busy || !config.url} onClick={save}>
          验证并保存 Jellyfin
        </Button>
        {config.server && (
          <Button
            variant="outline"
            className="ml-2"
            onClick={() =>
              watch<{ name: string }>('server/check', 'POST')
                .then((x) => toast.success('已连接 ' + x.name))
                .catch(report)
            }
          >
            检查已保存的连接
          </Button>
        )}
      </section>
      {config.server && (
        <section className={panel}>
          <h3 className="font-semibold">Webhook 配置</h3>
          <p>
            在 Jellyfin Webhook 插件中添加 Generic Destination，选择 Playback
            Stop 和 User Data Saved。使用 Jellyfin 可访问的 MAM 地址，发送
            application/json。
          </p>
          <pre className="bg-muted rounded-lg p-4 overflow-auto text-xs select-all">
            {location.origin}/api/watch-sync/webhook
          </pre>
          <Button
            variant="outline"
            onClick={async () => {
              if (
                config.configured &&
                !confirm('旧 Secret 将立即失效，继续轮换？')
              )
                return;
              try {
                show(
                  (await watch<{ secret: string }>('webhook/rotate', 'POST'))
                    .secret,
                );
                set({ ...config, configured: true });
              } catch (e) {
                report(e);
              }
            }}
          >
            {config.configured ? '轮换' : '生成'} X-MAM-Secret
          </Button>
          {secret && (
            <div>
              仅显示一次，请复制到同名请求头。
              <pre className="select-all break-all whitespace-pre-wrap">
                {secret}
              </pre>
              <Button variant="ghost" onClick={() => show('')}>
                隐藏
              </Button>
            </div>
          )}
          <pre className="bg-muted rounded-lg p-4 overflow-auto text-xs select-all">
            {template}
          </pre>
          <div className="flex justify-between items-center">
            最近收到的事件
            <Button
              variant="ghost"
              onClick={() =>
                watch<Server>('diagnostics')
                  .then((c) => set({ ...config, events: c.events }))
                  .catch(report)
              }
            >
              刷新
            </Button>
          </div>
          {!config.events?.length && (
            <p className="text-muted-foreground">
              尚未收到有效事件。请检查地址、请求头与模板。
            </p>
          )}
          {config.events?.map((x, i) => (
            <p className="text-xs" key={i}>
              {new Date(x.at * 1000).toLocaleString()} · {x.kind} ·{' '}
              {x.user.slice(0, 8)} · {x.bound ? '已绑定' : '未绑定'}
            </p>
          ))}
        </section>
      )}
    </div>
  );
}
