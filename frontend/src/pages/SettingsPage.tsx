import { useState } from 'react';
import { Link, useLocation, unstable_usePrompt } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import GeneralConfigForm from '@/components/settings/GeneralConfigForm';
import QbitConfigForm from '@/components/settings/QbitConfigForm';
import TorrentConfigForm from '@/components/settings/TorrentConfigForm';
import JellyfinPanel from '@/components/settings/JellyfinPanel';
import { useConfig } from '@/hooks/useConfig';

const connections = [
  ['/admin/connections/qbittorrent', 'qBittorrent'],
  ['/admin/connections/jellyfin', 'Jellyfin'],
  ['/admin/connections/metadata', 'API 与元数据'],
];
const settings = [
  ['/admin/settings', '通用设置'],
  ['/admin/settings?tab=torrent', '种子处理'],
];

export default function SettingsPage() {
  const { pathname, search } = useLocation();
  const services = pathname.startsWith('/admin/connections');
  const tabs = services ? connections : settings;
  const active = services ? pathname : settings[new URLSearchParams(search).get('tab') === 'torrent' ? 1 : 0][0];
  return <>
    <nav className="flex gap-2 border-b">
      {tabs.map(([path, title]) => <Link key={path} to={path}
        aria-current={path === active ? 'page' : undefined}
        className={'px-4 py-3 text-sm font-semibold ' + (path === active
          ? 'border-b-2 border-primary text-primary' : 'text-muted-foreground hover:text-primary')}>
        {title}
      </Link>)}
    </nav>
    {active === '/admin/connections/jellyfin' ? <JellyfinPanel /> : <ConfigEditor key={active} active={active} />}
  </>;
}

function ConfigEditor({ active }: { active: string }) {
  const { config, loading, error, dirty, saved, handleChange, handleSave } = useConfig();
  const [saving, setSaving] = useState(false);
  const count = Object.keys(dirty).length;
  unstable_usePrompt({
    when: ({ currentLocation, nextLocation }) => count > 0 && (
      currentLocation.pathname !== nextLocation.pathname || currentLocation.search !== nextLocation.search
    ),
    message: '当前设置尚未保存，确定放弃更改并离开？',
  });
  if (loading) return <p>正在加载设置…</p>;
  if (!config) return <p className="text-destructive">{error}</p>;
  const props = { config, dirty, onChange: handleChange };
  return <>
    {active === '/admin/connections/qbittorrent' ? <QbitConfigForm {...props} />
      : active === '/admin/settings?tab=torrent' ? <TorrentConfigForm {...props} />
      : <GeneralConfigForm {...props} metadata={active === '/admin/connections/metadata'} />}
    <div className="sticky bottom-4 bg-card rounded-xl shadow-md border p-4 flex items-center justify-end gap-4">
      {error ? <p className="text-destructive text-sm">{error}</p>
        : <span className="text-muted-foreground text-sm">{saved ? '设置已保存' : count ? count + ' 项未保存' : ''}</span>}
      <Button disabled={!count || saving} onClick={async () => {
        setSaving(true);
        await handleSave();
        setSaving(false);
      }}>{saving ? '正在保存…' : '保存设置'}</Button>
    </div>
  </>;
}
