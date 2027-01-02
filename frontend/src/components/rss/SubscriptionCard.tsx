import { episodeRangeTotal } from '@/lib/utils';
import { useAccount } from '@/api/auth';
import { useState } from 'react';
import type { SubscriptionOut } from '@/types/preview';

interface Props {
  subscription: SubscriptionOut;
  onOpenHistory: (bangumiId: number, subscription: SubscriptionOut) => void;
  onUnsubscribe: (bangumiId: number, subscription: SubscriptionOut) => void;
  onActivate: (bangumiId: number) => Promise<void>;
  onEditMapping: (bangumiId: number, name: string) => void;
}

export default function SubscriptionCard({ subscription: s, onOpenHistory, onUnsubscribe, onActivate, onEditMapping }: Props) {
  const isAdmin = useAccount().role === 'admin';
  const rangeStart = s.bgm?.sortrange?.[0] ?? 1;
  const totalEps = episodeRangeTotal(s.bgm?.sortrange);
  const downloaded = s.downloaded_count || 0;
  const progressPct = (episode: number) => totalEps > 0 && episode > 0
    ? Math.min(100, Math.max(0, ((episode - rangeStart + 1) / totalEps) * 100))
    : 0;
  const isActive = s.active !== 0;
  const hue = (s.bangumi_id * 137) % 360;
  const [imgError, setImgError] = useState(false);
  const showImage = !!(s.poster_url && !imgError);

  return (
    <div className="group relative bg-card rounded-xl overflow-hidden sakura-shadow transition-all duration-300 hover:-translate-y-1 hover:shadow-lg">
      {/* Poster area — gradient background always visible, image renders on top when available */}
      <div
        className="aspect-[2/3] relative overflow-hidden cursor-pointer"
        style={{ background: `linear-gradient(135deg, hsl(${hue},45%,35%), hsl(${(hue+40)%360},35%,20%))` }}
        onClick={() => onOpenHistory(s.bangumi_id, s)}
      >
        {/* Bangumi poster image — loads on top of gradient background */}
        {showImage && (
          <img
            src={s.poster_url!}
            alt={s.name}
            className="absolute inset-0 w-full h-full object-cover"
            onError={() => setImgError(true)}
            loading="lazy"
          />
        )}

        {/* First-letter placeholder — only visible when poster image is absent */}
        {!showImage && (
          <div className="absolute inset-0 flex items-center justify-center p-4">
            <span className="text-3xl font-bold text-white/25">{(s.name || '?')[0]}</span>
          </div>
        )}

        {/* Rating badge — only shown when rating > 0 */}
        {(s.bgm?.rating != null && s.bgm.rating > 0) && (
          <div className="absolute top-3 left-3 bg-secondary text-white text-[10px] font-bold px-2 py-1 rounded-full glass-effect">
            BGM {s.bgm.rating.toFixed(1)} / 10
          </div>
        )}

        {/* Gradient overlay */}
        <div className="absolute inset-0 bg-gradient-to-t from-black/60 via-transparent to-transparent opacity-60" />

        {/* Hover action overlay */}
        <div className="absolute inset-0 flex flex-col items-center justify-center gap-3 opacity-0 group-hover:opacity-100 transition-all duration-300 translate-y-4 group-hover:translate-y-0 bg-primary/20 backdrop-blur-[2px]">
          <button
            className="bg-card text-primary p-3 rounded-full shadow-md hover:bg-accent hover:text-accent-foreground transition-colors cursor-pointer"
            onClick={(e) => { e.stopPropagation(); onOpenHistory(s.bangumi_id, s); }}
            title="Download History"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
              <path d="M3 3v18h18"/><path d="m19 9-5 5-4-4-3 3"/>
            </svg>
          </button>
          <button
            type="button"
            className="bg-card text-primary p-3 rounded-full shadow-md hover:bg-accent hover:text-accent-foreground transition-colors cursor-pointer"
            onClick={(e) => { e.stopPropagation(); onEditMapping(s.bangumi_id, s.name); }}
            title="编辑映射"
            aria-label="编辑映射"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              <path d="M12 20h9M16.5 3.5a2.12 2.12 0 0 1 3 3L9 17l-4 1 1-4Z" />
            </svg>
          </button>
          {isActive ? isAdmin && (
            <button
              className="bg-card text-destructive p-3 rounded-full shadow-md hover:bg-destructive hover:text-destructive-foreground transition-colors cursor-pointer"
              onClick={(e) => { e.stopPropagation(); onUnsubscribe(s.bangumi_id, s); }}
              title="Unsubscribe"
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
              </svg>
            </button>
          ) : (
            <button
              className="bg-card text-success p-3 rounded-full shadow-md hover:bg-success hover:text-white transition-colors cursor-pointer"
              onClick={(e) => { e.stopPropagation(); onActivate(s.bangumi_id); }}
              title="Restore"
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <polyline points="23 4 23 10 17 10"/><path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10"/>
              </svg>
            </button>
          )}
        </div>
      </div>

      {/* Info area */}
      <div className="p-4 space-y-3">
        <div className="flex justify-between items-start gap-2">
          <h3 className="text-sm font-semibold truncate leading-tight" title={s.name}>
            {s.name}
          </h3>
          <span className={`shrink-0 text-[10px] font-semibold px-2 py-1 rounded-full ${
            isActive
              ? 'bg-accent/15 text-accent'
              : 'bg-muted text-muted-foreground'
          }`}>
            {isActive ? 'Ongoing' : 'Completed'}
          </span>
        </div>
        <div className="space-y-1.5">
          <div className="flex justify-between text-[10px] font-semibold text-muted-foreground">
            <span>Progress</span>
            <span className="text-primary font-bold">{downloaded} / {totalEps || '?'}</span>
          </div>
          <div className="relative h-1.5 w-full bg-muted rounded-full overflow-hidden">
            <div
              className="absolute inset-y-0 left-0 bg-secondary rounded-full transition-all"
              style={{ width: `${progressPct(s.backup_max_episode || 0)}%` }}
            />
            <div
              className="absolute inset-y-0 left-0 bg-accent rounded-full transition-all"
              style={{ width: `${progressPct(s.primary_max_episode || 0)}%` }}
            />
          </div>
        </div>
        {/* Tags */}
        <div className="flex flex-wrap gap-1">
          {s.primary.subgroup_name && (
            <span className="text-[9px] px-1.5 py-0.5 rounded bg-muted text-muted-foreground truncate max-w-[80px]" title={s.primary.subgroup_name}>
              {s.primary.subgroup_name}
            </span>
          )}
          {s.primary.filter_tags.length > 0
            ? s.primary.filter_tags.slice(0, 2).map(t => (
                <span key={t} className="text-[9px] px-1.5 py-0.5 rounded bg-muted text-muted-foreground">{t}</span>
              ))
            : <span className="text-[9px] px-1.5 py-0.5 rounded bg-muted text-muted-foreground">Any</span>
          }
          {s.backup.subgroup_name && (
            <span className="text-[9px] px-1.5 py-0.5 rounded bg-amber-500/10 text-amber-600 dark:text-amber-400" title={s.backup.subgroup_name}>
              backup
            </span>
          )}
        </div>
        {(!s.resource_identity.tmdb_series_id && !s.resource_identity.tmdb_movie_id) && (
          <p className="text-xs text-destructive">缺少 TMDB 关联{s.resource_identity.media_type === 'tv' ? '，可通过编辑映射补充。' : '。'}</p>
        )}
      </div>
    </div>
  );
}
