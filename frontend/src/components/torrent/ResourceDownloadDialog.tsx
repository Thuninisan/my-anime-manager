import { useState } from 'react';
import type { ResourceDownloadOptions } from '@/api/torrentApi';
import { Button } from '@/components/ui/button';
import { DialogRoot, DialogContent, DialogHeader, DialogTitle, DialogBody, DialogFooter } from '@/components/ui/dialog';

interface Props {
  options: ResourceDownloadOptions;
  onCancel: () => void;
  onConfirm: (replaceBangumiId?: number) => void;
}

export default function ResourceDownloadDialog({ options, onCancel, onConfirm }: Props) {
  const [replace, setReplace] = useState<boolean | null>(options.overlap ? null : false);
  const { subscriptions, video_count, disabled_reason } = options;

  return (
    <DialogRoot open onOpenChange={open => { if (!open) onCancel(); }}>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto">
        <DialogHeader><DialogTitle>检测到已有 RSS 订阅</DialogTitle></DialogHeader>
        <DialogBody className="space-y-3 text-sm">
          <ul>
            {subscriptions.map(sub => (
              <li key={sub.bangumi_id} className="flex justify-between gap-3">
                <strong>{sub.name || `Bangumi #${sub.bangumi_id}`}</strong>
                <span className="shrink-0 text-muted-foreground">RSS 已记录 {sub.count} 集</span>
              </li>
            ))}
          </ul>
          <p>已选择 {video_count} 个视频，请选择下载方式。</p>
          <label className="flex gap-3 rounded-lg border p-3 cursor-pointer has-checked:border-primary has-disabled:cursor-not-allowed">
            <input type="radio" name="download-mode" disabled={options.overlap} checked={replace === false} onChange={() => setReplace(false)} />
            <span>独立下载<span className="block text-muted-foreground">{options.overlap ? '已选集数与 RSS 下载记录重叠，请取消重复集数或选择整季替换。' : '保留 RSS 订阅及下载记录。'}</span></span>
          </label>
          <label className="flex gap-3 rounded-lg border p-3 cursor-pointer has-checked:border-destructive has-disabled:cursor-not-allowed">
            <input type="radio" name="download-mode" checked={replace === true} disabled={!!disabled_reason} onChange={() => setReplace(true)} />
            <span>替换原有 RSS 资源
              <span className={disabled_reason ? 'block text-muted-foreground' : 'block text-destructive'}>
                {disabled_reason || '新视频下载完成并通过检查后，将删除旧 RSS 种子及其文件，清空下载历史并取消订阅。此操作无法撤销。'}
              </span>
            </span>
          </label>
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" onClick={onCancel}>取消</Button>
          <Button disabled={replace === null} variant={replace ? 'destructive' : 'default'} onClick={() => onConfirm(replace ? subscriptions[0].bangumi_id : undefined)}>
            {replace === null ? '请选择下载方式' : replace ? '确认下载并替换' : '确认独立下载'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </DialogRoot>
  );
}
