const field = 'rounded-lg border bg-background px-3 py-2 text-sm min-w-0';
export default function PasswordField({ old = false }: { old?: boolean }) {
  return <input className={field} type="password" required minLength={10} maxLength={128}
    autoComplete={old ? 'current-password' : 'new-password'} name={old ? 'old' : 'password'}
    placeholder={old ? '当前密码' : '新密码（10 至 128 个字符）'} />;
}
