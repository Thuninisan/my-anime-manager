import { auth, refreshTabs, useAccount } from '@/api/auth';
import { useEffect, useState } from 'react';
import { watch, type Overview, report } from '@/api/watch';
import { Link, Outlet, useLocation } from 'react-router-dom';
import { Toaster } from 'sonner';
import { useTheme } from '@/hooks/useTheme';
import { IconSpa, IconSun, IconMoon, IconUser } from '@/components/icons';
import { adminGroups, adminPages, appPages, Back, dashboard } from './navigation';

const row = 'flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-sm font-medium transition-colors cursor-pointer ';
const normal = row + 'text-muted-foreground hover:bg-muted hover:text-foreground';

export default function AppLayout() {
  const account = useAccount();
  const isAdmin = account.role === 'admin';
  const { theme, toggleTheme } = useTheme();
  const { pathname, search, hash } = useLocation();
  const admin = isAdmin && pathname.startsWith('/admin');
  const current = [...appPages, ...adminPages].find(p => p.path === pathname || (p !== dashboard && pathname.startsWith(p.path + '/')))
    ?? { title: '我的账号', Icon: IconUser };
  const [back, setBack] = useState('/rss');
  const [expired, setExpired] = useState(0);
  const url = pathname + search + hash;
  if (back !== url && (appPages.some(p => p.path === pathname) || pathname === '/account')) {
    setBack(url);
  }
  useEffect(() => { window.scrollTo(0, 0); }, [pathname]);
  useEffect(() => {
    let live = true;
    const refresh = () => watch<Overview>('overview').then(o => {
      if (live) setExpired(o.expired);
    }).catch(error => console.warn('读取个人观看同步授权状态失败', error));
    void refresh();
    const timer = window.setInterval(refresh, 30000);
    return () => { live = false; window.clearInterval(timer); };
  }, []);

  function item({ path, title, Icon }: typeof dashboard) {
    const active = current.title === title;
    return <Link key={path} to={path} aria-current={active ? 'page' : undefined}
      className={active ? row + 'bg-primary/10 text-primary font-bold' : normal}>
      <Icon />{title}
      {path === '/watch-sync' && expired > 0 && <span className="ml-auto text-destructive">{expired}</span>}
    </Link>;
  }

  return (
    <div className="flex min-h-screen bg-background custom-scrollbar">
      <Toaster richColors closeButton />
      <aside className="h-screen w-64 fixed left-0 top-0 bg-card shadow-md flex flex-col gap-2 px-5 py-5 z-30 overflow-y-auto">
        <div className="flex items-center gap-3 mb-3">
          <div className="w-10 h-10 rounded-full bg-accent flex items-center justify-center text-white sakura-shadow">
            <IconSpa />
          </div>
          <div>
            <h1 className="text-lg font-bold text-primary leading-tight">Anime Manager</h1>
            <p className="text-[10px] font-semibold uppercase tracking-widest text-muted-foreground/60">
              {admin ? '管理控制台' : 'Sakura Breeze'}
            </p>
          </div>
        </div>

        <nav className="space-y-1">
          {admin ? <>
            <Link className={normal} to={back}><Back />返回应用</Link>
            {item(dashboard)}
            {adminGroups.map(group => <div key={group.title} className="space-y-1">
              <h3 className="px-3 pt-4 pb-1 text-xs font-semibold text-muted-foreground">{group.title}</h3>
              {group.pages.map(item)}
            </div>)}
          </> : appPages.map(item)}
        </nav>
        <div className="mt-auto pt-3 border-t space-y-1">
          {isAdmin && !admin && <Link to="/admin" className={normal}><dashboard.Icon />管理控制台</Link>}
          <button onClick={toggleTheme} className={normal}>
            {theme === 'dark' ? <IconSun /> : <IconMoon />}{theme === 'dark' ? '浅色模式' : '深色模式'}
          </button>
          <details key={pathname}>
            <summary className={normal + ' list-none'}><IconUser /><span className="truncate">{account.username}</span>
              <span className="ml-auto text-xs">{isAdmin ? '管理员' : '用户'}</span>
            </summary>
            <Link to="/account" className={normal}>我的账号</Link>
            <button className={normal} onClick={() => auth('logout', {}).then(refreshTabs).catch(report)}>退出登录</button>
          </details>
        </div>
      </aside>
      <main className="flex-1 min-w-0 ml-64 p-6 pb-24">
        <header className="sticky top-0 z-20 bg-background/90 backdrop-blur-md shadow-sm flex items-center gap-3 px-6 py-3 max-w-[1200px] mx-auto mb-6 rounded-xl">
          {admin && <><Link to="/admin" className="text-muted-foreground hover:text-primary text-sm">管理控制台</Link><span className="text-muted-foreground">/</span></>}
          <span className="text-primary"><current.Icon /></span>
          <h2 className="text-lg font-bold">{current.title}</h2>
        </header>
        <div className="max-w-[1200px] mx-auto space-y-6"><Outlet /></div>
      </main>
    </div>
  );
}
