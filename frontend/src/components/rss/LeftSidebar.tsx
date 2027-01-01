import { useAccount } from '@/api/auth';
import type { DownloadHistoryResponse, SubscriptionOut } from '@/types/preview';

function getMikanUrl(sub: SubscriptionOut | null): string | undefined {
  for (const rssUrl of [sub?.primary?.rss_url, sub?.backup?.rss_url]) {
    if (!rssUrl) continue;
    try {
      const url = new URL(rssUrl);
      const mikanId = url.searchParams.get('bangumiId');
      if ((url.protocol === 'https:' || url.protocol === 'http:')
        && /^\/RSS\/Bangumi\/?$/i.test(url.pathname)
        && mikanId && /^\d+$/.test(mikanId)) {
        return new URL(`/Home/Bangumi/${mikanId}`, url.origin).href;
      }
    } catch {
      // Try the backup feed when the primary URL cannot be parsed.
    }
  }
  return undefined;
}

/* ── Metadata row helper ────────────────────────────────────── */

function Row({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex justify-between items-baseline gap-2">
      <span className="text-[10px] text-muted-foreground shrink-0">{label}</span>
      <span className={`text-xs font-medium text-foreground text-right truncate ${mono ? 'font-mono text-[10px]' : ''}`} title={value}>
        {value}
      </span>
    </div>
  );
}

/* ── Component ──────────────────────────────────────────────── */

interface Props {
  sub: SubscriptionOut | null;
  data: DownloadHistoryResponse | null;
  editingCard: 'primary' | 'backup' | null;
  editingExclude: string;
  deleteType: 'primary' | 'backup' | null;
  onStartEdit: (type: 'primary' | 'backup') => void;
  onExcludeChange: (val: string) => void;
  onSaveExclude: () => void;
  onSetDeleteType: (type: 'primary' | 'backup' | null) => void;
  onConfirmDelete: () => void;
}

export default function LeftSidebar({
  sub, data,
  editingCard, editingExclude, deleteType: _deleteType,
  onStartEdit, onExcludeChange, onSaveExclude,
  onSetDeleteType, onConfirmDelete: _onConfirmDelete,
}: Props) {
  const isAdmin = useAccount().role === 'admin';
  const isActive = sub?.active !== 0;
  const mikanUrl = getMikanUrl(sub);

  return (
    <aside className="w-full md:w-72 bg-muted/40 border-r border-border flex flex-col shrink-0">
      {/* Poster */}
      <div className="p-5">
        <div className="relative aspect-[3/4] rounded-lg overflow-hidden shadow-sm">
          <div className="w-full h-full"
              style={{
                background: `linear-gradient(135deg, hsl(${(sub?.bangumi_id || 1) * 137 % 360},45%,35%), hsl(${((sub?.bangumi_id || 1) * 137 + 40) % 360},35%,20%))`,
              }}
            >
              <div className="absolute inset-0 flex items-center justify-center">
                <span className="text-4xl font-bold text-white/25">
                  {(sub?.name || data?.name || '?')[0]}
                </span>
              </div>
          </div>
          {sub?.poster_url && <img src={sub.poster_url} alt={sub.name} className="absolute inset-0 w-full h-full object-cover" onError={(event) => { event.currentTarget.style.display = 'none'; }} />}
          {(sub?.bgm?.rating != null && sub.bgm.rating > 0) && (
            <div className="absolute top-3 left-3 bg-secondary text-white text-[10px] font-bold px-2 py-1 rounded-full shadow-sm">
              BGM {sub.bgm.rating.toFixed(1)} / 10
            </div>
          )}
        </div>
      </div>

      {/* Metadata */}
      <div className="px-5 pb-5 flex-1 overflow-y-auto">
        <h2 className="text-lg font-bold text-foreground leading-tight">
          {sub?.name || data?.name || '...'}
        </h2>
        <p className="text-sm text-muted-foreground mt-1 flex items-center gap-2">
          Season {data?.bgm_season || sub?.bgm?.season || '?'}
          {sub?.backup?.subgroup_name && (
            <>
              <span className="text-muted-foreground/40">·</span>
              <span className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full text-xs font-medium ${
                isActive
                  ? 'bg-amber-500/10 text-amber-600'
                  : 'bg-emerald-500/10 text-emerald-600'
              }`}>
                <span className={`w-1.5 h-1.5 rounded-full ${isActive ? 'bg-amber-500' : 'bg-emerald-500'}`} />
                {isActive ? 'Ongoing' : 'Completed'}
              </span>
            </>
          )}
        </p>

        {/* Status card — only when single RSS (backup absent, more room) */}
        {!sub?.backup?.subgroup_name && (
          <div className="mt-3 my-4">
            <span className="text-[13px] uppercase tracking-wider text-muted-foreground font-semibold block mb-1.5">Status</span>
            <span className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-sm font-semibold ${
              isActive
                ? 'bg-amber-500/10 text-amber-600'
                : 'bg-emerald-500/10 text-emerald-600'
            }`}>
              <span className={`w-2 h-2 rounded-full ${isActive ? 'bg-amber-500' : 'bg-emerald-500'}`} />
              {isActive ? 'Ongoing' : 'Completed'}
            </span>
          </div>
        )}

        <div className={sub?.backup?.subgroup_name ? 'mt-4 space-y-2.5' : 'mt-4 space-y-2.5'}>
          {/* ── Primary RSS card ── */}
          <div className="relative group bg-muted/30 rounded-lg p-3 space-y-1.5">
            <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Primary RSS</div>
            <Row label="Sub Group" value={sub?.primary?.subgroup_name || '—'} />
            <Row label="Tags" value={sub?.primary?.filter_tags?.length ? sub.primary.filter_tags.join(', ') : '无'} />
            {editingCard === 'primary' ? (
              <div className="flex justify-between items-baseline gap-2">
                <span className="text-[10px] text-muted-foreground shrink-0">Exclude</span>
                <input
                  value={editingExclude}
                  onChange={e => onExcludeChange(e.target.value)}
                  onBlur={onSaveExclude}
                  onKeyDown={e => { if (e.key === 'Enter') onSaveExclude(); }}
                  className="text-xs bg-background border border-border rounded px-1.5 py-0.5 w-24 text-right focus:outline-none focus:border-primary"
                  autoFocus
                />
              </div>
            ) : (
              <Row label="Exclude" value={sub?.primary?.exclude_patterns?.length ? sub.primary.exclude_patterns.join(', ') : '无'} />
            )}
            <Row label="RSS" value={sub?.primary?.rss_url || '—'} mono />

            {editingCard !== 'primary' && (
              <div className="absolute inset-0 rounded-lg bg-primary/5 backdrop-blur-[1px] opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center gap-3">
                <button className="bg-card text-foreground p-2.5 rounded-full shadow-md hover:bg-accent hover:text-accent-foreground transition-colors cursor-pointer"
                  onClick={(e) => { e.stopPropagation(); onStartEdit('primary'); }}
                  title="Edit exclude patterns"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>
                  </svg>
                </button>
                {isAdmin && <button className="bg-card text-destructive p-2.5 rounded-full shadow-md hover:bg-destructive hover:text-destructive-foreground transition-colors cursor-pointer"
                  onClick={(e) => { e.stopPropagation(); onSetDeleteType('primary'); }}
                  title="Delete primary RSS"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                    <polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/>
                  </svg>
                </button>}
              </div>
            )}
          </div>

          {/* ── Backup RSS card ── */}
          {sub?.backup?.subgroup_name && (
            <div className="relative group bg-muted/30 rounded-lg p-3 space-y-1">
              <div className="text-[10px] uppercase tracking-wider text-muted-foreground">Backup RSS</div>
              <Row label="Sub Group" value={sub.backup.subgroup_name} />
              <Row label="Tags" value={sub?.backup?.filter_tags?.length ? sub.backup.filter_tags.join(', ') : '无'} />
              {editingCard === 'backup' ? (
                <div className="flex justify-between items-baseline gap-2">
                  <span className="text-[10px] text-muted-foreground shrink-0">Exclude</span>
                  <input
                    value={editingExclude}
                    onChange={e => onExcludeChange(e.target.value)}
                    onBlur={onSaveExclude}
                    onKeyDown={e => { if (e.key === 'Enter') onSaveExclude(); }}
                    className="text-xs bg-background border border-border rounded px-1.5 py-0.5 w-24 text-right focus:outline-none focus:border-primary"
                    autoFocus
                  />
                </div>
              ) : (
                <Row label="Exclude" value={sub?.backup?.exclude_patterns?.length ? sub.backup.exclude_patterns.join(', ') : '无'} />
              )}
              <Row label="RSS" value={sub.backup.rss_url || '—'} mono />

              {editingCard !== 'backup' && (
                <div className="absolute inset-0 rounded-lg bg-primary/5 backdrop-blur-[1px] opacity-0 group-hover:opacity-100 transition-opacity flex items-center justify-center gap-3">
                  <button className="bg-card text-foreground p-2.5 rounded-full shadow-md hover:bg-accent hover:text-accent-foreground transition-colors cursor-pointer"
                    onClick={(e) => { e.stopPropagation(); onStartEdit('backup'); }}
                    title="Edit backup exclude patterns"
                  >
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <path d="M17 3a2.85 2.83 0 1 1 4 4L7.5 20.5 2 22l1.5-5.5Z"/>
                    </svg>
                  </button>
                  {isAdmin && <button className="bg-card text-destructive p-2.5 rounded-full shadow-md hover:bg-destructive hover:text-destructive-foreground transition-colors cursor-pointer"
                    onClick={(e) => { e.stopPropagation(); onSetDeleteType('backup'); }}
                    title="Delete backup RSS"
                  >
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                      <polyline points="3 6 5 6 21 6"/><path d="M19 6v14a2 2 0 0 1-2 2H7a2 2 0 0 1-2-2V6m3 0V4a2 2 0 0 1 2-2h4a2 2 0 0 1 2 2v2"/><line x1="10" y1="11" x2="10" y2="17"/><line x1="14" y1="11" x2="14" y2="17"/>
                  </svg>
                </button>}
              </div>
            )}
          </div>
          )}

        </div>
      </div>

      {/* Mikan link — fixed at bottom */}
      <div className="p-3 border-t border-border shrink-0">
        <a
          href={mikanUrl}
          target="_blank"
          rel="noopener noreferrer"
          aria-disabled={!mikanUrl}
          title={mikanUrl ? '打开该条目的 Mikan 页面' : '该条目没有可用的 Mikan 链接'}
          className={`w-full flex items-center justify-center gap-2 px-4 py-2 bg-primary/10 text-primary transition-colors rounded-full text-sm font-bold ${mikanUrl ? 'hover:bg-primary/20 cursor-pointer' : 'opacity-50 cursor-not-allowed'}`}
        >
          <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path d="M15 3h6v6m0-6L10 14m-1-9H5a2 2 0 00-2 2v12a2 2 0 002 2h12a2 2 0 002-2v-4" strokeLinecap="round" strokeLinejoin="round" strokeWidth="2"/>
          </svg>
          转到 Mikan
        </a>
      </div>
    </aside>
  );
}
