import { IconTorrent, IconRss, IconResources, IconExplore, IconSettings, IconUser } from '@/components/icons';

function symbol(path: string) {
  return function SymbolIcon({ size = 20 }: { size?: number }) {
    return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden><path d={path} /></svg>;
  };
}

const Sync = symbol('M3 12a9 9 0 0 1 15-6l3 3m0-6v6h-6M21 12A9 9 0 0 1 6 18l-3-3m0 6v-6h6');
const Grid = symbol('M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z');
const Plug = symbol('M8 3v5m8-5v5M5 8h14v3a7 7 0 0 1-14 0zM12 18v4');
const Update = symbol('M12 16V3m-5 5 5-5 5 5M4 15v5h16v-5');
export const Back = symbol('M20 12H4m7-7-7 7 7 7');

export const appPages = [
  { path: '/rss', title: '订阅', Icon: IconRss },
  { path: '/resources', title: '资源', Icon: IconResources },
  { path: '/explore', title: '探索', Icon: IconExplore },
  { path: '/torrent', title: '种子处理', Icon: IconTorrent },
  { path: '/watch-sync', title: '观看同步', Icon: Sync },
];
export const dashboard = { path: '/admin', title: '概览', Icon: Grid };
export const adminGroups = [
  { title: '业务管理', pages: [
    { path: '/admin/users', title: '用户管理', Icon: IconUser, description: '账号、角色与访问权限' },
    { path: '/admin/watch-sync', title: '同步管理', Icon: Sync, description: '全局绑定、历史记录与待处理任务' },
    { path: '/admin/rss', title: 'RSS 管理', Icon: IconRss, description: '映射数据、轮询与全局排除词' },
    { path: '/admin/resources', title: '资源采集', Icon: IconResources, description: '采集来源与轮询间隔' },
    { path: '/admin/nfo', title: 'NFO 管理', Icon: IconTorrent, description: '查找文件与补写媒体 ID' },
  ] },
  { title: '系统管理', pages: [
    { path: '/admin/connections', title: '服务连接', Icon: Plug, description: '下载器、Jellyfin 与 API 密钥' },
    { path: '/admin/settings', title: '系统设置', Icon: IconSettings, description: '目录、代理与种子处理规则' },
    { path: '/admin/updates', title: '系统更新', Icon: Update, description: '查看版本与应用更新' },
  ] },
];
export const adminPages = [dashboard, ...adminGroups.flatMap(group => group.pages)];
