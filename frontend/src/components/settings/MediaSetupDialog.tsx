import { useEffect, useState } from 'react';
import { auth, refreshTabs } from '@/api/auth';
import { Button } from '@/components/ui/button';
import { DialogRoot, DialogContent, DialogHeader, DialogTitle, DialogDescription, DialogBody, DialogFooter } from '@/components/ui/dialog';
import { useConfig } from '@/hooks/useConfig';
import { useTheme } from '@/hooks/useTheme';
import { MediaDirectoryFields } from './GeneralConfigForm';

function AdminSetup() {
  useTheme();
  const { config, loading, error, saved, handleChange, handleSave, dirty } = useConfig(true);
  const [busy, setBusy] = useState(false);
  const [logoutError, setLogoutError] = useState('');
  useEffect(() => {
    if (saved || (config?.MEDIA_ROOT && !dirty.MEDIA_ROOT)) window.location.reload();
  }, [saved, config?.MEDIA_ROOT, dirty.MEDIA_ROOT]);

  return (
    <DialogRoot open>
      <DialogContent className="flex max-h-[92dvh] w-[calc(100%-2rem)] max-w-xl flex-col">
        <DialogHeader><DialogTitle>确认媒体目录和下载方式</DialogTitle></DialogHeader>
        <DialogBody className="min-h-0 overflow-y-auto space-y-4">
          <DialogDescription>
            新版默认由 qBittorrent 直接下载到媒体库。若要保留独立做种目录，请开启硬链接并核对下载源路径。
          </DialogDescription>
          <p className="rounded-lg bg-muted p-3 text-sm">网页更新不会更改 Docker 挂载。请填写容器内已挂载的路径，例如 /Media，避免将媒体写入容器临时存储。</p>
          {loading && <p>正在读取原有设置…</p>}
          {config && <fieldset disabled={busy} className="space-y-4 min-w-0">
            <MediaDirectoryFields config={config} dirty={dirty} onChange={handleChange} />
          </fieldset>}
        </DialogBody>
        {(error || logoutError) && <p role="alert" className="px-6 py-2 text-sm text-destructive break-all">{error || logoutError}</p>}
        <DialogFooter>
          <Button variant="ghost" disabled={busy} onClick={() => auth('logout', {}).then(refreshTabs).catch(e => setLogoutError(e.message))}>退出登录</Button>
          {!config && error
            ? <Button onClick={() => window.location.reload()}>重新读取</Button>
            : <Button disabled={busy || !config?.MEDIA_ROOT.trim()} onClick={async () => {
                setBusy(true);
                await handleSave();
                setBusy(false);
              }}>{busy ? '正在保存…' : '保存并继续'}</Button>}
        </DialogFooter>
      </DialogContent>
    </DialogRoot>
  );
}

export default function MediaSetupDialog({ admin }: { admin: boolean }) {
  const [open, setOpen] = useState(true);
  if (admin) return <AdminSetup />;
  return (
    <DialogRoot open={open} onOpenChange={setOpen}>
      <DialogContent className="w-[calc(100%-2rem)] max-w-md">
        <DialogHeader><DialogTitle>媒体目录待确认</DialogTitle></DialogHeader>
        <DialogBody>
          <DialogDescription>新版调整了下载方式。请联系管理员确认媒体目录和硬链接设置，确认前建议暂缓提交新下载。</DialogDescription>
        </DialogBody>
        <DialogFooter><Button onClick={() => setOpen(false)}>知道了</Button></DialogFooter>
      </DialogContent>
    </DialogRoot>
  );
}
