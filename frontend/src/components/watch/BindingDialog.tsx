import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import {
  DialogRoot,
  DialogContent,
  DialogTitle,
  DialogHeader,
  DialogBody,
  DialogFooter,
} from '@/components/ui/dialog';
import {
  watch,
  field,
  report,
  type Policy,
  type Binding,
  type Choice,
} from '@/api/watch';
const defaults: Policy = {
  libraries: [],
  add: true,
  finish: false,
  manual: true,
  held: 'keep',
  undo: false,
  undo_mode: 'owned',
  hours: 0,
  strategy: 'add',
};
export function BindingDialog({
  binding,
  reauth,
  close,
}: {
  binding?: Binding;
  reauth: boolean;
  close: (id?: string) => void;
}) {
  const [step, go] = useState(reauth ? 1 : binding ? 2 : 0);
  const [users, setUsers] = useState<Choice[]>([]),
    [libs, setLibs] = useState<Choice[]>([]);
  const [user, choose] = useState(binding?.jelly ?? ''),
    [token, type] = useState('');
  const [identity, verify] = useState<{ id: number; name: string }>();
  const [busy, wait] = useState(false);
  const [p, set] = useState(binding?.policy ?? defaults);
  useEffect(() => {
    if (!binding) watch<Choice[]>('users').then(setUsers).catch(report);
    return () => type('');
  }, [binding]);
  useEffect(() => {
    if (user && !reauth) {
      let live = true;
      watch<Choice[]>('libraries?user=' + user)
        .then((x) => {
          if (live) setLibs(x);
        })
        .catch(report);
      return () => {
        live = false;
      };
    }
  }, [user, reauth]);
  async function next() {
    wait(true);
    try {
      if (step === 1) {
        if (reauth) {
          await watch('bindings/' + binding!.id + '/reauthorize', 'POST', {
            token,
          });
          close();
          return;
        }
        verify(
          await watch<{ id: number; name: string }>('identity/verify', 'POST', {
            token,
          }),
        );
      }
      if (step === 3) {
        if (binding) {
          await watch('bindings/' + binding.id, 'PATCH', { policy: p });
          close();
        } else
          close(
            (
              await watch<{ id: string }>('bindings', 'POST', {
                policy: p,
                token,
                user,
                bgm: identity?.id,
              })
            ).id,
          );
        return;
      }
      go(step + 1);
    } catch (e) {
      report(e);
    } finally {
      wait(false);
    }
  }
  return (
    <DialogRoot
      open
      onOpenChange={(v) => {
        if (!v && !busy) close();
      }}
    >
      <DialogContent>
        <DialogHeader>
          <DialogTitle>
            {reauth
              ? '重新授权'
              : binding
                ? '编辑绑定'
                : '新增绑定 · ' + (step + 1) + ' / 4'}
          </DialogTitle>
        </DialogHeader>
        <DialogBody className="space-y-4 text-sm max-h-[65vh] overflow-auto">
          {step === 0 && (
            <label>
              Jellyfin 用户
              <select
                className={field}
                value={user}
                onChange={(e) => {
                  choose(e.target.value);
                  setLibs([]);
                  set({ ...p, libraries: [] });
                }}
              >
                <option value="">选择用户</option>
                {users.map((u) => (
                  <option key={u.id} value={u.id}>
                    {u.name}
                  </option>
                ))}
              </select>
            </label>
          )}
          {step === 1 && (
            <label>
              Bangumi Access Token
              <input
                type="password"
                autoComplete="new-password"
                value={token}
                onChange={(e) => type(e.target.value)}
                className={field}
              />
            </label>
          )}
          {identity && step > 1 && (
            <p className="font-semibold text-primary">
              {users.find((x) => x.id === user)?.name} → {identity.name} · #
              {identity.id}
            </p>
          )}
          {step === 2 && (
            <>
              <p>选择允许同步的媒体库</p>
              {libs.map((l) => (
                <label className="block" key={l.id}>
                  <input
                    type="checkbox"
                    checked={p.libraries.includes(l.id)}
                    onChange={(e) =>
                      set({
                        ...p,
                        libraries: e.target.checked
                          ? [...p.libraries, l.id]
                          : p.libraries.filter((id) => id !== l.id),
                      })
                    }
                  />{' '}
                  {l.name}
                </label>
              ))}
            </>
          )}
          {step === 3 && (
            <>
              {(
                [
                  ['add', '未收藏时加入在看'],
                  ['finish', '正片全部看完或独立电影看完时标记作品看过'],
                  ['manual', '同步手动标记'],
                  ['undo', '允许取消已看'],
                ] as const
              ).map(([k, label]) => (
                <label key={k} className="block">
                  <input
                    type="checkbox"
                    checked={p[k]}
                    onChange={(e) => set({ ...p, [k]: e.target.checked })}
                  />{' '}
                  {label}
                </label>
              ))}
              {p.undo && (
                <select
                  className={field}
                  value={p.undo_mode}
                  onChange={(e) => set({ ...p, undo_mode: e.target.value })}
                >
                  <option value="owned">仅撤销 MAM 写入</option>
                  <option value="all">
                    遵循 Jellyfin，允许撤销原有章节记录
                  </option>
                </select>
              )}
              <label className="block">
                搁置与抛弃
                <select
                  className={field}
                  value={p.held}
                  onChange={(e) => set({ ...p, held: e.target.value })}
                >
                  <option value="keep">仅更新章节</option>
                  <option value="skip">跳过</option>
                  <option value="resume">恢复在看</option>
                </select>
              </label>
              <label className="block">
                差异检查间隔（小时，0 关闭）
                <input
                  className={field}
                  type="number"
                  min={0}
                  value={p.hours}
                  onChange={(e) => set({ ...p, hours: +e.target.value })}
                />
              </label>
              {p.hours > 0 && (
                <>
                  <select
                    className={field}
                    value={p.strategy}
                    onChange={(e) => set({ ...p, strategy: e.target.value })}
                  >
                    <option value="add">仅补已看</option>
                    <option value="all">同步全部允许的变化</option>
                    <option value="report">仅报告</option>
                  </select>
                  <p>首次仅建立基线。关闭手动标记后，来源不明的变化仅报告。</p>
                </>
              )}
            </>
          )}
        </DialogBody>
        <DialogFooter>
          <Button variant="ghost" disabled={busy} onClick={() => close()}>
            取消
          </Button>
          {!reauth && step > (binding ? 2 : 0) && (
            <Button
              variant="outline"
              disabled={busy}
              onClick={() => go(step - 1)}
            >
              上一步
            </Button>
          )}
          <Button
            onClick={next}
            disabled={
              busy ||
              !user ||
              (step === 1 && !token.trim()) ||
              (step === 2 && !p.libraries.length)
            }
          >
            {busy
              ? '处理中…'
              : step === 1
                ? '验证授权'
                : step === 3
                  ? '保存绑定'
                  : '下一步'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </DialogRoot>
  );
}
