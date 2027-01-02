import { Dialog } from '@base-ui/react/dialog';
import type { TorrentPreviewResponse } from '@/types/preview';
import { useCallback, useEffect, useRef, useState } from 'react';
import TorrentUpload from '@/components/torrent/TorrentUpload';
import TorrentPreview from '@/components/torrent/TorrentPreview';
import PosterCard from '@/components/shared/PosterCard';
import { useAccount } from '@/api/auth';
import { updateTorrentVersion, getTorrentCollections, parseAndSearchTorrent, previewRssTorrent, type TorrentCollectionCard } from '@/api/torrentApi';
import { useLocation, useNavigate } from 'react-router-dom';
import { previewResourceTorrent } from '@/api/resourcesApi';

export default function TorrentPage() {
  const isAdmin = useAccount().role === 'admin';
  const [editing, setEditing] = useState(false);
  const [versionError, setVersionError] = useState('');
  const location = useLocation();
  const navigate = useNavigate();
  const replacement = location.state as { replaceBangumiId?: number; replaceName?: string; resourceId?: number; rssTorrentUrl?: string } | null;
  const rssTorrentUrl = replacement?.rssTorrentUrl;
  const [searchResult, setSearchResult] = useState<TorrentPreviewResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [resourceLoading, setResourceLoading] = useState(false);
  const [resourceAttempt, setResourceAttempt] = useState(0);
  const completedResourceRequest = useRef<string | null>(null);
  const resourceRequest = useRef<{
    key: string;
    promise: Promise<TorrentPreviewResponse>;
  } | null>(null);
  const [collections, setCollections] = useState<TorrentCollectionCard[]>([]);
  const [collectionsError, setCollectionsError] = useState<string | null>(null);
  const [collectionsLoading, setCollectionsLoading] = useState(true);

  const refreshCollections = useCallback(async () => {
    try {
      const items = await getTorrentCollections();
      setCollections(items);
      setCollectionsError(null);
    } catch (err) {
      setCollectionsError(err instanceof Error ? err.message : 'Failed to load torrents');
    } finally {
      setCollectionsLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshCollections();
    const timer = window.setInterval(() => { void refreshCollections(); }, 15000);
    return () => window.clearInterval(timer);
  }, [refreshCollections]);

  useEffect(() => {
    if (!replacement?.resourceId && !rssTorrentUrl) return;
    const requestKey = `${location.key}:${replacement?.resourceId ?? rssTorrentUrl}:${resourceAttempt}`;
    // Activity reconnects effects on return; keep an already loaded preview intact.
    if (completedResourceRequest.current === requestKey) return;
    let active = true;
    setResourceLoading(true);
    setError(null);
    setSearchResult(null);
    // StrictMode and Activity reconnect effects; share the pending request.
    if (resourceRequest.current?.key !== requestKey) {
      resourceRequest.current = {
        key: requestKey,
        promise: replacement?.resourceId ? previewResourceTorrent(replacement.resourceId) : previewRssTorrent(rssTorrentUrl!),
      };
    }
    void resourceRequest.current.promise.then((result) => {
      if (!active) return;
      completedResourceRequest.current = requestKey;
      setSearchResult(result);
    }).catch((cause) => {
      if (active) setError(cause instanceof Error ? cause.message : '资源种子预览失败');
    }).finally(() => {
      if (active) setResourceLoading(false);
    });
    return () => {
      active = false;
    };
  }, [replacement?.resourceId, rssTorrentUrl, location.key, resourceAttempt]);

  // Parse-and-search handler for the upload dropzone
  const handleParseTorrent = async (file: File) => {
    setError(null);
    try {
      const result = await parseAndSearchTorrent(file);
      setSearchResult(result);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Unknown error');
      setSearchResult(null);
    }
  };

  const handleClosePreview = () => {
    setSearchResult(null);
    if (replacement?.replaceBangumiId || replacement?.resourceId || rssTorrentUrl) navigate('/torrent', { replace: true, state: null });
  };

  const showOverlay = searchResult && !searchResult.error && searchResult.parsed_files;

  return (
    <>
      {replacement?.replaceBangumiId && <div className="mb-4 rounded-lg border border-primary p-4 text-sm">正在替换 {replacement.replaceName || replacement.replaceBangumiId} 的 RSS 文件。请上传种子，并逐集确认映射。</div>}
      {resourceLoading && <p role="status" className="mb-4 rounded-lg border border-border p-4 text-sm">正在解析资源种子…</p>}
      {/* Upload dropzone — always visible, dimmed when overlay is open */}
      <div className={showOverlay || resourceLoading ? 'opacity-40 pointer-events-none select-none' : ''}>
        <TorrentUpload onParse={handleParseTorrent} />
      </div>

      <section className="mt-8">
        <div className="mb-4 flex items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">Torrent Collections</h2>
          <button type="button" onClick={() => void refreshCollections()} className="text-sm text-primary hover:underline cursor-pointer">Refresh</button>
        </div>
        {versionError && <p role="alert" className="mb-4 text-sm text-destructive">{versionError}</p>}
        {collectionsError && <p role="alert" className="mb-4 text-sm text-destructive">{collectionsError}</p>}
        {collectionsLoading ? (
          <p className="text-sm text-muted-foreground">Loading torrents...</p>
        ) : collections.length === 0 ? (
          <p className="text-sm text-muted-foreground">No torrents yet. Add a torrent to see it here.</p>
        ) : (
          <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-4 xl:grid-cols-5 gap-4">
            {collections.map((item) => (
              <div key={item.card_key}>
                <PosterCard
                  bangumiId={item.bangumi_id ?? undefined}
                  name={item.title_cn || (item.bangumi_id ? `Bangumi ${item.bangumi_id}` : '未匹配 Bangumi')}
                  posterUrl={item.poster_url}
                  tags={item.tags}
                />
                {isAdmin && item.editable && (
                  <label className="mt-2 flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
                    <input type="checkbox" className="accent-primary" checked={!!item.is_bd} disabled={editing}
                      onChange={async event => {
                        const value = event.target.checked;
                        if (!window.confirm(`将此种子中的所有视频标记为${value ? 'BD' : '普通版'}并更新 NFO？`)) return;
                        setEditing(true);
                        setVersionError('');
                        try {
                          await updateTorrentVersion(item.info_hash, value);
                          await refreshCollections();
                        } catch (err) {
                          setVersionError(err instanceof Error ? err.message : '修改版本失败');
                        } finally {
                          setEditing(false);
                        }
                      }} />
                    BD 版本（整个种子）
                  </label>
                )}
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Error */}
      {error && (
        <div className="flex items-center justify-center py-20">
          <div className="glass-card rounded-xl p-8 text-center max-w-[500px] w-full sakura-shadow border-l-4 border-l-destructive">
            <div className="w-14 h-14 bg-destructive/10 rounded-full flex items-center justify-center mx-auto mb-4">
              <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" className="text-destructive">
                <circle cx="12" cy="12" r="10" />
                <line x1="12" y1="8" x2="12" y2="12" />
                <line x1="12" y1="16" x2="12.01" y2="16" />
              </svg>
            </div>
            <h2 className="text-lg font-semibold text-destructive mb-2">Processing Failed</h2>
            <p className="text-sm text-muted-foreground mb-6 whitespace-pre-wrap">{error}</p>
            <button
              className="inline-flex items-center gap-2 rounded-lg bg-primary text-primary-foreground px-5 py-2.5 text-sm font-semibold hover:bg-primary/85 shadow-md shadow-primary/15 transition cursor-pointer"
              onClick={() => {
                setError(null);
                if (replacement?.resourceId || rssTorrentUrl) setResourceAttempt((attempt) => attempt + 1);
              }}
            >
              Try Again
            </button>
          </div>
        </div>
      )}

      {/* Parse error from server */}
      {searchResult?.error && (
        <div className="max-w-4xl mx-auto mt-4 glass-card rounded-xl p-4">
          <div className="flex items-center justify-between mb-2">
            <span className="text-sm font-semibold text-destructive">Error</span>
            <button
              className="text-muted-foreground hover:text-foreground text-lg leading-none cursor-pointer"
              onClick={handleClosePreview}
            >
              &times;
            </button>
          </div>
          <pre className="text-xs text-muted-foreground">{searchResult.error}</pre>
        </div>
      )}

      {/* ── Preview Overlay ── */}
      {showOverlay && (
        <Dialog.Root open onOpenChange={(open) => { if (!open) handleClosePreview(); }}>
          <Dialog.Portal>
            <Dialog.Backdrop className="fixed inset-0 z-40 bg-black/50 backdrop-blur-sm" />
            <Dialog.Popup
              aria-label="种子匹配预览"
              className="fixed inset-y-0 right-0 left-64 z-40 overflow-y-auto overscroll-contain custom-scrollbar bg-background shadow-2xl"
            >
              <TorrentPreview
                key={searchResult.preview_id}
                replaceBangumiId={replacement?.replaceBangumiId}
                searchResult={searchResult}
                onPreviewChange={setSearchResult}
                onClose={handleClosePreview}
                onTorrentAdded={() => void refreshCollections()}
              />
            </Dialog.Popup>
          </Dialog.Portal>
        </Dialog.Root>
      )}
    </>
  );
}
