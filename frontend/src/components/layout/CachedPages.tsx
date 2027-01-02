import { useAccount } from '@/api/auth';
import AccountPage from '@/pages/AccountPage';
import UsersPage from '@/pages/admin/UsersPage';
import WatchSyncPage from '@/pages/WatchSyncPage';
import { Activity, useEffect, useState } from 'react';
import { Navigate, Route, Routes, useLocation, type Location } from 'react-router-dom';
import TorrentPage from '@/pages/TorrentPage';
import RssPage from '@/pages/RssPage';
import SettingsPage from '@/pages/SettingsPage';
import ResourcesPage from '@/pages/ResourcesPage';
import ExplorePage from '@/pages/ExplorePage';

import { appPages } from './navigation';
import DashboardPage from '@/pages/admin/DashboardPage';
import { NfoPanel } from '@/components/watch/NfoPanel';
import ResourceSourcesPanel from '@/components/settings/ResourceSourcesPanel';
import RssToolsPanel from '@/components/settings/RssToolsPanel';
import UpdatePanel from '@/components/settings/UpdatePanel';

const legacySettings: Record<string, string> = {
  config: '/admin/settings',
  torrent: '/admin/settings?tab=torrent',
  qbit: '/admin/connections/qbittorrent',
  jellyfin: '/admin/connections/jellyfin',
  tools: '/admin/rss',
  resources: '/admin/resources',
  updates: '/admin/updates',
};

function AdminRoutes() {
  const location = useLocation();
  return <Routes>
    <Route path="admin" element={<DashboardPage />} />
    <Route path="admin/users" element={<UsersPage />} />
    <Route path="admin/nfo" element={<NfoPanel key={location.key} initial={location.state?.query ?? ''} />} />
    <Route path="admin/rss" element={<RssToolsPanel />} />
    <Route path="admin/resources" element={<ResourceSourcesPanel />} />
    <Route path="admin/updates" element={<UpdatePanel />} />
    <Route path="admin/connections" element={<Navigate replace to="/admin/connections/qbittorrent" />} />
    <Route path="admin/connections/qbittorrent" element={<SettingsPage />} />
    <Route path="admin/connections/jellyfin" element={<SettingsPage />} />
    <Route path="admin/connections/metadata" element={<SettingsPage />} />
    <Route path="admin/settings" element={<SettingsPage />} />
    <Route path="*" element={<Navigate replace to="/admin" />} />
  </Routes>;
}

const CACHE_TTL_MS = 5 * 60 * 1000;
const PAGE_PATHS = new Set([...appPages.map(p => p.path), '/admin/watch-sync']);

interface CachedPage {
  location: Location;
  expiresAt: number | null;
}

export default function CachedPages() {
  const location = useLocation();
  const isAdmin = useAccount().role === 'admin';
  const [cache, setCache] = useState<{ location: Location; pages: CachedPage[] }>(
    () => ({ location, pages: PAGE_PATHS.has(location.pathname) ? [{ location, expiresAt: null }] : [] }),
  );

  // 隐藏的页面继续使用各自的路由状态。
  if (cache.location !== location) {
    // 只在路由变化时记录缓存时间。
    // eslint-disable-next-line react-hooks/purity
    const now = Date.now();
    const pages = cache.pages
      .filter((page) => page.expiresAt === null || page.expiresAt > now)
      .map((page) => page.location.pathname === location.pathname
        ? { location, expiresAt: null }
        : { ...page, expiresAt: page.expiresAt ?? now + CACHE_TTL_MS });
    if (PAGE_PATHS.has(location.pathname) && !pages.some((page) => page.location.pathname === location.pathname)) {
      pages.push({ location, expiresAt: null });
    }
    setCache({ location, pages });
  }

  useEffect(() => {
    const deadlines = cache.pages.flatMap((page) => page.expiresAt === null ? [] : [page.expiresAt]);
    if (!deadlines.length) return;
    const timer = window.setTimeout(() => {
      setCache((current) => ({
        ...current,
        pages: current.pages.filter((page) => page.expiresAt === null || page.expiresAt > Date.now()),
      }));
    }, Math.max(0, Math.min(...deadlines) - Date.now()));
    return () => window.clearTimeout(timer);
  }, [cache]);

  const { pathname, search } = location;
  const legacyTab = new URLSearchParams(search).get('tab') ?? 'config';
  const admin = pathname === '/admin' || pathname.startsWith('/admin/');
  return (
    <>
      {pathname === '/account' && <AccountPage />}
      {pathname === '/resource' && <Navigate to="/resources" replace />}
      {pathname === '/settings' && <Navigate replace to={isAdmin && Object.hasOwn(legacySettings, legacyTab)
        ? legacySettings[legacyTab] : isAdmin ? '/admin/settings' : '/explore'} />}
      {pathname === '/watch-admin' && <Navigate to={isAdmin ? '/admin/watch-sync' : '/watch-sync'} replace />}
      {admin && pathname !== '/admin/watch-sync' && (isAdmin ? <AdminRoutes /> : <Navigate to="/explore" replace />)}
      {cache.pages.map((page) => (
        <Activity key={page.location.pathname} mode={page.location.pathname === location.pathname ? 'visible' : 'hidden'}>
          <Routes location={page.location}>
            <Route path="torrent" element={<TorrentPage />} />
            <Route path="rss" element={<RssPage />} />
            <Route path="admin/watch-sync" element={isAdmin ? <WatchSyncPage manage /> : <Navigate to="/watch-sync" replace />} />
            <Route path="watch-sync" element={<WatchSyncPage />} />
            <Route path="resources" element={<ResourcesPage />} />
            <Route path="explore" element={<ExplorePage />} />
          </Routes>
        </Activity>
      ))}
    </>
  );
}
