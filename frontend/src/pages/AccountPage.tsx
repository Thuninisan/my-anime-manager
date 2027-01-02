import Password from '@/components/shared/PasswordField';
import { toast } from 'sonner';
import { auth, refreshTabs, useAccount } from '@/api/auth';
import { Button } from '@/components/ui/button';

const panel = 'bg-card border rounded-xl p-5 space-y-4';
const report = (e: Error) => toast.error(e.message);

export default function AccountPage() {
  const account = useAccount();
  return <>
    <section className={panel}>
      <div className="flex justify-between items-center gap-4">
        <h3 className="font-bold break-all">{account.username} · {account.role}</h3>
        <Button variant="outline" onClick={() => auth('logout', {}).then(refreshTabs).catch(report)}>退出登录</Button>
      </div>
      <form className="flex flex-wrap gap-3 items-center" onSubmit={e => {
        e.preventDefault();
        auth('password', Object.fromEntries(new FormData(e.currentTarget))).then(refreshTabs).catch(report);
      }}>
        <Password old /><Password /><Button type="submit">修改密码并重新登录</Button>
      </form>
    </section>
  </>;
}
