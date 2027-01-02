import { childPath, mediaDirs } from '@/hooks/useConfig';
import { useState } from 'react';
import type { AppConfig } from '@/types/preview';
import { Switch } from '@/components/ui/switch';
import { cn } from '@/lib/utils';

/* ======== Section Card ======== */
function SectionCard({ icon, title, children }: { icon: React.ReactNode; title: string; children: React.ReactNode }) {
  return (
    <section className="bg-card rounded-xl sakura-shadow border border-border/30 p-6">
      <div className="flex items-center gap-2 mb-5">
        <span className="text-lg">{icon}</span>
        <h3 className="text-base font-semibold text-foreground">{title}</h3>
      </div>
      {children}
    </section>
  );
}

/* ======== Field ======== */
function FieldRow({ label, hint, children }: { label: string; hint?: string; children: React.ReactNode }) {
  return (
    <div>
      <label className="block text-xs font-semibold text-muted-foreground mb-1.5">{label}</label>
      {children}
      {hint && <p className="text-[11px] text-muted-foreground/70 mt-1">{hint}</p>}
    </div>
  );
}

/* ======== Main ======== */
interface Props {
  config: AppConfig;
  dirty: Partial<AppConfig>;
  onChange: (key: keyof AppConfig, value: string) => void;
}

function fieldStyles(dirty: Partial<AppConfig>) {
  return (key: keyof AppConfig) => cn(
    "w-full p-3 rounded-lg border bg-background focus:border-primary focus:ring-1 focus:ring-primary/20 transition-all outline-none text-sm",
    key in dirty
      ? "border-yellow-500/40 ring-1 ring-yellow-500/20"
      : "border-border",
  );
}

export function MediaDirectoryFields({ config, dirty, onChange }: Props) {
  const fieldClass = fieldStyles(dirty);
  return (
    <>
      <FieldRow label="媒体根目录" hint="保存时创建目录，不移动已有文件。以后更换根目录时，自定义路径保持不变。">
        <input aria-label="媒体根目录" className={fieldClass('MEDIA_ROOT')} placeholder="/Media" value={config.MEDIA_ROOT}
          onChange={e => onChange('MEDIA_ROOT', e.target.value)} />
      </FieldRow>
      <div className="flex items-center justify-between gap-4">
        <div>
          <label htmlFor="hardlink-enabled" className="text-sm font-medium">启用硬链接</label>
          <p className="text-xs text-muted-foreground mt-1">{config.HARDLINK_ENABLED
            ? '先下载到源目录，完成后硬链接入库。源目录和媒体库须在同一文件系统和挂载点。'
            : '由 qBittorrent 直接下载到番剧或剧场版目录，无需额外的下载源目录。'}</p>
        </div>
        <Switch id="hardlink-enabled" checked={config.HARDLINK_ENABLED}
          onCheckedChange={checked => onChange('HARDLINK_ENABLED', String(checked))} />
      </div>
      {(Object.keys(mediaDirs) as (keyof typeof mediaDirs)[]).map(key => {
        if (key === 'TORRENT_DOWNLOAD_PATH' && !config.HARDLINK_ENABLED) return null;
        const name = mediaDirs[key];
        const fallback = config.MEDIA_ROOT ? childPath(config.MEDIA_ROOT, name) : '';
        return (
          <FieldRow key={key} label={key === 'TORRENT_DOWNLOAD_PATH' ? '硬链接（qBittorrent 下载源目录）' : name + '目录'}>
            <div className="flex items-center gap-3">
              <input aria-label={name + '目录'} className={fieldClass(key)} value={config[key]} placeholder={fallback}
                onChange={e => onChange(key, e.target.value)} />
              {fallback && config[key] && config[key] !== fallback && (
                <button type="button" className="shrink-0 text-xs text-primary cursor-pointer"
                  onClick={() => onChange(key, fallback)}>跟随根目录</button>
              )}
            </div>
          </FieldRow>
        );
      })}
      <p className="text-xs text-muted-foreground">请确保 qBittorrent 和 MAM 使用相同的容器内下载路径。开关只影响新任务。</p>
    </>
  );
}

export default function GeneralConfigForm({ config, dirty, onChange }: Props) {
  const [lastProxyHost, setLastProxyHost] = useState('');
  const proxyEnabled = Boolean(config.PROXY_HOST);

  const toggleProxy = (enabled: boolean) => {
    if (!enabled) {
      setLastProxyHost(config.PROXY_HOST);
      onChange('PROXY_HOST', '');
    } else {
      onChange('PROXY_HOST', lastProxyHost || '127.0.0.1');
    }
  };

  const fieldClass = fieldStyles(dirty);

  const val = (k: keyof AppConfig) => {
    const v = config[k];
    return typeof v === 'number' ? String(v) : (v as string);
  };

  return (
    <div className="flex flex-col gap-6">
      {/* ── API & Metadata ── */}
      <SectionCard icon={<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-primary"><path d="M21 2l-2 2m-7.61 7.61a5.5 5.5 0 1 1-7.778 7.778 5.5 5.5 0 0 1 7.777-7.777zm0 0L15.5 7.5m0 0l3 3L22 7l-3-3m-3.5 3.5L19 4"/></svg>} title="API &amp; Metadata">
        <div className="grid grid-cols-1 gap-5">
          <FieldRow label="TMDB API Key" hint="Used for fetching series artwork and descriptions.">
            <input
              className={fieldClass('TMDB_API_KEY')}
              type="password"
              value={val('TMDB_API_KEY') === '***' ? '' : val('TMDB_API_KEY')}
              placeholder={val('TMDB_API_KEY') === '***' ? '••••••••••••••••' : 'your TMDB API key'}
              onChange={e => onChange('TMDB_API_KEY', e.target.value)}
            />
          </FieldRow>
          <FieldRow label="TVDB API Key" hint="Used for fetching TVDB series metadata.">
            <input
              className={fieldClass('TVDB_API_KEY')}
              type="password"
              value={val('TVDB_API_KEY') === '***' ? '' : val('TVDB_API_KEY')}
              placeholder={val('TVDB_API_KEY') === '***' ? '••••••••••••••••' : 'your TVDB API key'}
              onChange={e => onChange('TVDB_API_KEY', e.target.value)}
            />
          </FieldRow>
          <FieldRow label="DeepSeek API Key" hint="Used for AI-powered features via DeepSeek.">
            <input
              className={fieldClass('DEEPSEEK_API_KEY')}
              type="password"
              value={val('DEEPSEEK_API_KEY') === '***' ? '' : val('DEEPSEEK_API_KEY')}
              placeholder={val('DEEPSEEK_API_KEY') === '***' ? '••••••••••••••••' : 'your DeepSeek API key'}
              onChange={e => onChange('DEEPSEEK_API_KEY', e.target.value)}
            />
          </FieldRow>
          <div className="grid grid-cols-2 gap-5">
            <FieldRow label="Bangumi User-Agent">
              <input
                className={fieldClass('BANGUMI_UA')}
                type="text"
                value={val('BANGUMI_UA')}
                onChange={e => onChange('BANGUMI_UA', e.target.value)}
              />
            </FieldRow>
            <FieldRow label="API Request Delay (ms)">
              <input
                className={fieldClass('API_DELAY_MS')}
                type="number"
                value={val('API_DELAY_MS')}
                onChange={e => onChange('API_DELAY_MS', e.target.value)}
              />
            </FieldRow>
          </div>
        </div>
      </SectionCard>

      {/* ── Proxy Settings ── */}
      <SectionCard icon={<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-primary"><circle cx="12" cy="12" r="10"/><line x1="2" y1="12" x2="22" y2="12"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>} title="Proxy Settings">
        <div className="flex items-center justify-between mb-5">
          <span className="text-xs text-muted-foreground">HTTP proxy for external API requests</span>
          <label className="flex items-center gap-3 cursor-pointer">
            <Switch checked={proxyEnabled} onCheckedChange={toggleProxy} />
            <span className="text-xs font-semibold text-muted-foreground">
              {proxyEnabled ? 'Enabled' : 'Disabled'}
            </span>
          </label>
        </div>
        <div className="grid grid-cols-12 gap-5">
          <div className="col-span-9">
            <FieldRow label="Proxy Host">
              <input
                className={cn(fieldClass('PROXY_HOST'), !proxyEnabled && 'opacity-50')}
                type="text"
                placeholder="127.0.0.1"
                value={val('PROXY_HOST')}
                disabled={!proxyEnabled}
                onChange={e => onChange('PROXY_HOST', e.target.value)}
              />
            </FieldRow>
          </div>
          <div className="col-span-3">
            <FieldRow label="Port">
              <input
                className={cn(fieldClass('PROXY_PORT'), !proxyEnabled && 'opacity-50')}
                type="text"
                placeholder="7890"
                value={val('PROXY_PORT')}
                disabled={!proxyEnabled}
                onChange={e => onChange('PROXY_PORT', e.target.value)}
              />
            </FieldRow>
          </div>
        </div>
      </SectionCard>

      {/* ── Directories & URLs ── */}
      <SectionCard icon={<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" className="text-primary"><path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z"/></svg>} title="媒体目录与网址">
        <div className="flex flex-col gap-5">
          <MediaDirectoryFields config={config} dirty={dirty} onChange={onChange} />
          <FieldRow label="Mikan Base URL">
            <input
              className={fieldClass('MIKAN_BASE_URL')}
              type="text"
              value={val('MIKAN_BASE_URL')}
              onChange={e => onChange('MIKAN_BASE_URL', e.target.value)}
            />
          </FieldRow>
          <FieldRow
            label="RSS Path Template"
            hint="Variables: {`{series_name}`}, {`{bangumi_title}`}, {`{bgm_season}`}, {`{tvdb_season}`}, {`{tmdb_season}`}, {`{bangumi_sort}`}, {`{bangumi_ep}`}, {`{tvdb_episode}`}, {`{tmdb_episode}`}. Format specs supported (e.g. {`{tvdb_episode:02d}`}). Extension auto-appended."
          >
            <input
              className={fieldClass('RSS_PATH_TEMPLATE')}
              type="text"
              value={val('RSS_PATH_TEMPLATE')}
              onChange={e => onChange('RSS_PATH_TEMPLATE', e.target.value)}
            />
          </FieldRow>
        </div>
      </SectionCard>

      {/* ── Status bar ── */}
      <div className="bg-accent/10 p-5 rounded-xl border border-accent/20 flex items-center justify-between">
        <div className="flex items-center gap-4">
          <div className="w-10 h-10 rounded-full bg-accent flex items-center justify-center text-white">
            <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
          </div>
          <div>
            <p className="font-semibold text-sm text-foreground">Configuration Status</p>
            <p className="text-xs text-muted-foreground">
              {Object.keys(dirty).length > 0
                ? `${Object.keys(dirty).length} unsaved change(s) pending`
                : 'All settings saved and up to date.'}
            </p>
          </div>
        </div>
        <button
          className="px-4 py-2 bg-accent text-white rounded-lg text-xs font-bold hover:opacity-90 transition-opacity cursor-pointer"
          onClick={() => {}} // placeholder
        >
          Reset Defaults
        </button>
      </div>
    </div>
  );
}
