import { episodeRangeTotal } from '@/lib/utils';
import { useAccount } from '@/api/auth';
import type { CatalogSeason } from '@/types/episode';
import { useState, useEffect, useRef, useCallback } from 'react';
import type { DownloadHistoryResponse, EpisodeHistoryEntry, SubscriptionOut } from '@/types/preview';
import { updateSubscription, deleteSubscriptionRss, deleteEpisodeHistory, addEpisodeWithTorrent, replaceEpisodeWithTorrent, getTmdbSeasonMap, regenEpisodeNfo } from '@/api/rssApi';
import LeftSidebar from './LeftSidebar';
import EpisodeTable, { formatBytes } from './EpisodeTable';
import { showError, showLoadingToast, updateToast } from '@/lib/toast';
import { useNavigate } from 'react-router-dom';
import { useNfoRefresh } from '@/hooks/useNfoRefresh';
import NfoRefreshStatus from './NfoRefreshStatus';

interface Props {
  open: boolean;
  data: DownloadHistoryResponse | null;
  loading: boolean;
  subscription: SubscriptionOut | null;
  onClose: () => void;
  onRefresh: () => void;
  onSubscriptionChange: () => void;
}

export default function DownloadHistoryDialog({ open, data, loading, subscription, onClose, onRefresh, onSubscriptionChange }: Props) {
  const isAdmin = useAccount().role === 'admin';
  const navigate = useNavigate();
  // ── Local subscription state ──
  const [sub, setSub] = useState<SubscriptionOut | null>(subscription);
  useEffect(() => { setSub(subscription); }, [subscription]);

  const idRef = useRef<number | null>(null);
  useEffect(() => { if (sub) idRef.current = sub.bangumi_id; }, [sub]);
  const nfoRefresh = useNfoRefresh(sub?.bangumi_id ?? idRef.current, open, onRefresh);
  const [refreshingSort, setRefreshingSort] = useState<number | null>(null);

  // ── Fetch TMDB season/episode map on open ──
  const [tmdbSeasonMap, setTmdbSeasonMap] = useState<Record<string, CatalogSeason> | null>(null);
  useEffect(() => {
    if (!open || !sub?.resource_identity.tmdb_series_id) { setTmdbSeasonMap(null); return; }
    let cancelled = false;
    getTmdbSeasonMap(sub.resource_identity.tmdb_series_id)
      .then(data => { if (!cancelled) setTmdbSeasonMap(data); })
      .catch(() => { if (!cancelled) setTmdbSeasonMap(null); })
    return () => { cancelled = true; };
  }, [open, sub?.resource_identity.tmdb_series_id]);

  // ── Card editing ──
  const [editingCard, setEditingCard] = useState<'primary' | 'backup' | null>(null);
  const [editingExclude, setEditingExclude] = useState('');

  const startEdit = (type: 'primary' | 'backup') => {
    setEditingCard(type);
    const patterns = type === 'primary' ? sub?.primary?.exclude_patterns : sub?.backup?.exclude_patterns;
    setEditingExclude(patterns?.join(', ') ?? '');
  };

  const saveExclude = async () => {
    if (!idRef.current || !sub || !editingCard) { setEditingCard(null); return; }
    const patterns = editingExclude.split(',').map(s => s.trim()).filter(Boolean);
    const field = editingCard === 'primary' ? 'exclude_patterns' : 'backup_exclude_patterns';
    try { await updateSubscription(idRef.current, { [field]: patterns }); setSub(prev => prev ? { ...prev, [field]: patterns } : prev); } catch { /* */ }
    setEditingCard(null);
  };

  // ── RSS card delete ──
  const [deleteType, setDeleteType] = useState<'primary' | 'backup' | null>(null);

  const [deletingRss, setDeletingRss] = useState(false);

  const handleDeleteRss = async () => {
    if (!idRef.current || !deleteType || deletingRss) return;
    setDeletingRss(true);
    const toastId = showLoadingToast('正在删除 RSS 来源及相关单集文件...');
    try {
      const { deleted, warnings } = await deleteSubscriptionRss(idRef.current, deleteType);
      updateToast(toastId, warnings.length ? `清理完成：${warnings.join('；')}` : 'RSS 来源及相关单集文件已删除', 'success');
      onSubscriptionChange();
      if (deleted) { setDeleteType(null); onClose(); return; }
      setSub(prev => prev ? { ...prev, [deleteType]: {
        rss_url: '', subgroup_id: 0, subgroup_name: '', filter_tags: [], exclude_patterns: [],
      }} : prev);
      onRefresh();
      setDeleteType(null);
    } catch (error) {
      updateToast(toastId, error instanceof Error ? error.message : String(error), 'error');
      onRefresh();
    } finally {
      setDeletingRss(false);
    }
  };

  // ── Episode actions ──
  const fileInputRef = useRef<HTMLInputElement>(null);
  const fileIntentRef = useRef<{ type: 'add' | 'edit'; sort: number } | null>(null);

  const handleDeleteEpisode = async (sort: number) => {
    if (!data) return;
    try { await deleteEpisodeHistory(data.bangumi_id, sort); onRefresh(); } catch { /* */ }
  };

  // ── Replace confirmation ──
  const [replaceDialog, setReplaceDialog] = useState<{ sort: number; file: File } | null>(null);

  const confirmReplace = useCallback(async () => {
    const rd = replaceDialog;
    if (!rd || !data) return;
    setReplaceDialog(null);
    const toastId = showLoadingToast('单集种子替换中...');
    try {
      await replaceEpisodeWithTorrent(data.bangumi_id, rd.sort, rd.file);
      updateToast(toastId, '单集种子替换完成', 'success');
      onRefresh();
    } catch (e) {
      updateToast(toastId, e instanceof Error ? e.message : String(e), 'error');
    }
  }, [replaceDialog, data, onRefresh]);

  const handleFileChange = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    const intent = fileIntentRef.current;
    if (!file || !intent || !data) return;
    if (fileInputRef.current) fileInputRef.current.value = '';
    fileIntentRef.current = null;
    if (intent.type === 'edit') {
      setReplaceDialog({ sort: intent.sort, file });
    } else {
      const toastId = showLoadingToast('单集种子添加中...');
      try {
        await addEpisodeWithTorrent(data.bangumi_id, intent.sort, file);
        updateToast(toastId, '单集种子添加完成', 'success');
        onRefresh();
      } catch (e) {
        updateToast(toastId, e instanceof Error ? e.message : String(e), 'error');
      }
    }
  };

  // ── TMDB episode mapping ──
  const [expandedSort, setExpandedSort] = useState<number | null>(null);
  const [tmdbForm, setTmdbForm] = useState<{ ep: string; season: string }>({ ep: '', season: '' });

  const openTmdbDropdown = (sort: number, entry: EpisodeHistoryEntry) => {
    setExpandedSort(sort === expandedSort ? null : sort);

    // Saved coordinates → TMDB match → subscription default → fallback
    let season = entry.mapping?.tmdb_season_number != null ? String(entry.mapping?.tmdb_season_number) : '';
    let ep = entry.mapping?.tmdb_episode_number != null ? String(entry.mapping?.tmdb_episode_number) : '';

    if (tmdbSeasonMap) {
      // Filter out S00 (Specials) from default candidates
      const seasonKeys = Object.keys(tmdbSeasonMap).filter(k => k !== '0').sort((a, b) => Number(a) - Number(b));
      if (!season) {
        season = sub?.tmdb?.season != null ? String(sub.tmdb!.season) : (seasonKeys[0] || '');
      }
      if (season && tmdbSeasonMap[season] && !ep) {
        const seasonEps = tmdbSeasonMap[season].episodes;
        if (seasonEps.some(e => e.episode_number === sort)) {
          ep = String(sort);
        } else if (seasonEps.length > 0) {
          ep = String(seasonEps[0].episode_number);
        }
      }
    }

    // Fallback defaults — applies regardless of whether TMDB data is available,
    // uses the same values shown as input placeholders
    if (!season) season = String(sub?.tmdb?.season ?? 1);
    if (!ep) ep = String(sort);

    setTmdbForm({ ep, season });
  };

  const saveTmdbOverrides = async (sort: number, regen: boolean) => {
    if (!data || nfoRefresh.busy || refreshingSort !== null) return;
    const fields: Record<string, number> = {};
    if (tmdbForm.ep !== '') fields.tmdb_episode_number = Number(tmdbForm.ep);
    if (tmdbForm.season !== '') fields.tmdb_season_number = Number(tmdbForm.season);
    if (Object.keys(fields).length === 0) return;
    setRefreshingSort(sort);
    try {
      const res = await fetch(`/api/rss/v2/download-history/${data.bangumi_id}/${sort}${regen ? '?regen_nfo=true' : ''}`, {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(fields),
      });
      if (!res.ok) {
        const body = await res.json().catch(() => null);
        throw new Error(body?.detail || `保存失败 (HTTP ${res.status})`);
      }
      onRefresh();
      setExpandedSort(null);
    } catch (e) {
      showError(e);
    } finally { setRefreshingSort(null); }
  };

  const refreshNfo = async (sort: number) => {
    if (!data || nfoRefresh.busy || refreshingSort !== null) return;
    setRefreshingSort(sort);
    const epLabel = `EP${sort.toString().padStart(2, '0')}`;
    const toastId = showLoadingToast(`${epLabel} NFO 重新生成中...`);
    try {
      await regenEpisodeNfo(data.bangumi_id, sort);
      updateToast(toastId, `${epLabel} NFO 重新生成完成`, 'success');
      onRefresh();
      setExpandedSort(null);
    } catch (e) {
      const msg = e instanceof Error ? e.message : String(e);
      updateToast(toastId, `${epLabel} NFO 重新生成失败: ${msg}`, 'error');
    } finally { setRefreshingSort(null); }
  };

  // ── Render ──
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/40 backdrop-blur-sm">
      <div className="bg-card w-full max-w-6xl h-[85vh] rounded-xl shadow-2xl overflow-hidden flex flex-col md:flex-row">

        <LeftSidebar
          sub={sub} data={data}
          editingCard={editingCard} editingExclude={editingExclude}
          deleteType={deleteType}
          onStartEdit={startEdit} onExcludeChange={setEditingExclude}
          onSaveExclude={saveExclude}
          onSetDeleteType={setDeleteType} onConfirmDelete={handleDeleteRss}
        />

        <section className="flex-1 flex flex-col bg-background overflow-hidden min-w-0">
          <header className="p-5 border-b border-border flex flex-wrap gap-3 justify-between items-center shrink-0">
            <div>
              <h1 className="text-xl font-bold text-foreground">Episode Tracking</h1>
              <p className="text-sm text-muted-foreground mt-0.5">
                Downloaded{' '}
                <span className="font-bold text-foreground">
                  {data ? data.episodes.length : 0}/{episodeRangeTotal(data?.bgm_sortrange) || '?'}
                </span>{' '}
                episodes
              </p>
            </div>
            <div className="flex items-center gap-2">
              <button
                className="inline-flex items-center gap-2 border border-border px-3 py-2 rounded-lg text-sm font-medium hover:bg-muted disabled:opacity-50 disabled:cursor-not-allowed cursor-pointer"
                disabled={loading || !data?.episodes.length || nfoRefresh.busy || nfoRefresh.checking || refreshingSort !== null}
                title={!data?.episodes.length ? '暂无可刷新的下载记录' : '覆盖当前订阅的剧集、季和分集 NFO，包括人工修改的内容；不更新图片'}
                onClick={() => void nfoRefresh.start()}
              >
                <svg className={`h-4 w-4 shrink-0 ${nfoRefresh.busy ? 'animate-spin' : ''}`} fill="none" stroke="currentColor" viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M20 7v5h-5M4 17v-5h5M6.1 7a7 7 0 0111.6-2L20 8M4 16l2.3 3A7 7 0 0017.9 17" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
                {nfoRefresh.busy ? '正在刷新…' : '刷新全部 NFO'}
              </button>
              <button className="p-2 text-muted-foreground hover:text-foreground transition-colors cursor-pointer" onClick={onClose} aria-label="Close">
                <svg className="h-6 w-6" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path d="M6 18L18 6M6 6l12 12" strokeLinecap="round" strokeLinejoin="round" strokeWidth="2" />
                </svg>
              </button>
            </div>
          </header>

          <NfoRefreshStatus task={nfoRefresh.task} error={nfoRefresh.error} />

          <EpisodeTable
            data={data} loading={loading} sub={sub}
            fileInputRef={fileInputRef} fileIntentRef={fileIntentRef}
            expandedSort={expandedSort} tmdbForm={tmdbForm} setTmdbForm={setTmdbForm}
            tmdbSeasonMap={tmdbSeasonMap}
            onOpenTmdb={openTmdbDropdown} onSaveTmdb={saveTmdbOverrides} onRefreshNfo={refreshNfo}
            nfoBusy={nfoRefresh.busy || nfoRefresh.checking || refreshingSort !== null}
            onDeleteEpisode={handleDeleteEpisode}
            onClose={onClose}
          />

          {!loading && data && (
            <footer className="p-3 border-t border-border flex justify-between items-center shrink-0">
              <span className="text-xs text-muted-foreground">
                Total: {formatBytes(data.episodes.reduce((sum, e) => sum + (e.qbit?.size || 0), 0)) || '...'}
              </span>
              {isAdmin && sub?.active === 0 && data.episodes.length > 0 && (
                <button className="border border-primary text-primary px-4 py-2 rounded-lg text-sm font-semibold cursor-pointer" onClick={() => { onClose(); navigate('/torrent', { state: { replaceBangumiId: sub.bangumi_id, replaceName: sub.name } }); }}>
                  上传种子替换或补集
                </button>
              )}
              <button
                className="bg-primary text-primary-foreground px-6 py-2 rounded-lg text-sm font-semibold shadow-sm hover:shadow-md active:scale-95 transition-all cursor-pointer"
                onClick={onClose}
              >Close</button>
            </footer>
          )}
        </section>
      </div>

      {/* ── Delete RSS confirmation ── */}
      {deleteType && (
        <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/50 rounded-xl" onClick={() => { if (!deletingRss) setDeleteType(null); }}>
          <div className="bg-card rounded-xl p-6 shadow-2xl max-w-sm mx-4" onClick={e => e.stopPropagation()}>
            <h3 className="text-lg font-bold text-foreground">Delete {deleteType === 'primary' ? 'Primary' : 'Backup'} RSS?</h3>
            <p className="text-sm text-muted-foreground mt-2">
              This will delete this RSS source and its episodes, including video files, subtitles, episode NFOs and thumbnails.
              {' '}If this is the last RSS source, all remaining episodes (including manually added or replaced episodes) and the subscription will be removed.
              {' '}Show and season metadata and artwork will be kept.
            </p>
            <div className="flex gap-3 mt-5 justify-end">
              <button disabled={deletingRss} className="px-4 py-2 border border-border text-muted-foreground rounded-lg text-sm font-medium hover:bg-muted transition-colors cursor-pointer" onClick={() => { if (!deletingRss) setDeleteType(null); }}>Cancel</button>
              <button disabled={deletingRss} className="px-4 py-2 bg-destructive text-destructive-foreground rounded-lg text-sm font-semibold hover:bg-destructive/90 transition-colors cursor-pointer disabled:opacity-50" onClick={handleDeleteRss}>{deletingRss ? 'Deleting...' : 'Delete'}</button>
            </div>
          </div>
        </div>
      )}

      {/* ── Replace confirmation ── */}
      {replaceDialog && (
        <div className="absolute inset-0 z-10 flex items-center justify-center bg-black/50 rounded-xl" onClick={() => setReplaceDialog(null)}>
          <div className="bg-card rounded-xl p-6 shadow-2xl max-w-sm mx-4" onClick={e => e.stopPropagation()}>
            <h3 className="text-lg font-bold text-foreground">Replace EP{replaceDialog.sort.toString().padStart(2, '0')}?</h3>
            <p className="text-sm text-muted-foreground mt-2">
              This will delete the existing torrent and replace it with{' '}
              <span className="font-medium text-foreground">{replaceDialog.file.name}</span>.
              The new episode will be recorded as <span className="font-medium text-foreground">source: edit</span>.
            </p>
            <div className="flex gap-3 mt-5 justify-end">
              <button className="px-4 py-2 border border-border text-muted-foreground rounded-lg text-sm font-medium hover:bg-muted transition-colors cursor-pointer" onClick={() => setReplaceDialog(null)}>Cancel</button>
              <button className="px-4 py-2 bg-primary text-primary-foreground rounded-lg text-sm font-semibold hover:bg-primary/90 transition-colors cursor-pointer" onClick={confirmReplace}>Replace</button>
            </div>
          </div>
        </div>
      )}

      <input ref={fileInputRef} type="file" accept=".torrent" className="hidden" onChange={handleFileChange} />
    </div>
  );
}
