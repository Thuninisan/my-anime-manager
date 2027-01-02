import { useState } from 'react';
import type { ResourceDownloadOptions } from '@/api/torrentApi';
import { Button } from '@/components/ui/button';
import { DialogRoot, DialogContent, DialogHeader, DialogTitle, DialogBody, DialogFooter } from '@/components/ui/dialog';

type Strategy = 'replace' | 'fill';

interface Props {
  options: ResourceDownloadOptions;
  onCancel: () => void;
  onConfirm: (strategy: Strategy) => void;
}

export default function ResourceDownloadDialog({ options, onCancel, onConfirm }: Props) {
  const [strategy, setStrategy] = useState<Strategy>(options.replace.error ? 'fill' : 'replace');
  const protectedCount = options.groups.reduce((sum, group) => sum + group.protected, 0);
  const current = options[strategy];
  return (
    <DialogRoot open onOpenChange={open => { if (!open) onCancel(); }}>
      <DialogContent className="max-w-lg max-h-[90vh] overflow-y-auto">
        <DialogHeader><DialogTitle>发现已有资源</DialogTitle></DialogHeader>
        <DialogBody className="space-y-4 text-sm">
          <div className="max-h-52 overflow-auto">
            <table className="w-full text-right tabular-nums">
              <thead className="text-muted-foreground">
                <tr><th className="text-left">作品与来源</th><th>重复</th><th>保护</th><th>新增</th></tr>
              </thead>
              <tbody>{options.groups.map((group, index) => (
                <tr key={index} className="border-b">
                  <td className="py-2 text-left max-w-48 break-words">{group.name}
                    <span className="block text-xs text-muted-foreground">{group.sources.join(' / ') || '新资源'}</span>
                  </td>
                  <td>{group.overlap}</td><td>{group.protected}</td><td>{group.added}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          {protectedCount > 0 && <p>连载中或仍在处理的 {protectedCount} 个章节受保护，两种方式都会跳过。</p>}
          {(['replace', 'fill'] as const).map(mode => {
            const plan = options[mode];
            return (
              <label key={mode} className="flex gap-3 rounded-lg border p-3 cursor-pointer has-checked:border-primary has-disabled:cursor-not-allowed has-disabled:opacity-60">
                <input type="radio" name="download-mode" checked={!plan.error && strategy === mode}
                  disabled={!!plan.error} onChange={() => setStrategy(mode)} />
                <span>{mode === 'replace' ? '新资源覆盖旧资源' : '保留旧资源，仅补充缺失章节'}
                  <span className="block text-muted-foreground">
                    {plan.error || `替换 ${plan.replaced} 集，新增 ${plan.count - plan.replaced} 集，预计下载 ${(plan.size / 1024 ** 3).toFixed(2)} GiB`}
                  </span>
                </span>
              </label>
            );
          })}
          {current.replaced > 0 && !current.error && <p className="text-destructive">
            新视频就绪后将清理被覆盖的旧文件。未覆盖的章节会保留。全部替换后将移除原订阅或旧种子任务。
          </p>}
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" onClick={onCancel}>取消</Button>
          <Button disabled={!!current.error} variant={current.replaced ? 'destructive' : 'default'} onClick={() => onConfirm(strategy)}>
            {current.error ? '无可用下载方式' : current.replaced ? '确认下载并替换' : '确认补集'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </DialogRoot>
  );
}
