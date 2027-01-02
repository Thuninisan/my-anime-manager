import { useState, useEffect, useCallback } from 'react';
import type { AppConfig } from '@/types/preview';
import * as api from '@/api/torrentApi';

export const mediaDirs = {
  RSS_DOWNLOAD_PATH: '番剧',
  MOVIE_HARDLINK_PATH: '剧场版',
  TORRENT_DOWNLOAD_PATH: '硬链接',
} as const;

export function childPath(root: string, name: string) {
  return root.trim().replace(/\/+$/, '') + '/' + name;
}

interface UseConfigReturn {
  config: AppConfig | null;
  loading: boolean;
  error: string | null;
  dirty: Partial<AppConfig>;
  saved: boolean;
  handleChange: (key: keyof AppConfig, value: string) => void;
  handleSave: () => Promise<void>;
}

export function useConfig(preserveExistingPaths = false): UseConfigReturn {
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dirty, setDirty] = useState<Partial<AppConfig>>({});
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    api.getConfig()
      .then(cfg => { setConfig(cfg); setLoading(false); })
      .catch(err => {
        setError(err instanceof Error ? err.message : 'Failed');
        setLoading(false);
      });
  }, []);

  const handleChange = useCallback((key: keyof AppConfig, value: string) => {
    if (!config) return;
    const current = config[key];
    let newVal: string | number | boolean = value;
    if (typeof current === 'boolean') {
      newVal = value === 'true';
    } else if (typeof current === 'number') {
      newVal = value === '' ? 0 : parseInt(value, 10);
      if (isNaN(newVal as number)) return;
    }
    setDirty(prev => {
      const next = { ...prev };
      if (key === 'MEDIA_ROOT') {
        const previous = prev.MEDIA_ROOT ?? config.MEDIA_ROOT;
        for (const dir of Object.keys(mediaDirs) as (keyof typeof mediaDirs)[]) {
          const name = mediaDirs[dir];
          const path = prev[dir] ?? config[dir];
          const custom = preserveExistingPaths && path && path !== childPath('/Media', name);
          const follows = !path || (previous ? path === childPath(previous, name)
            : !config.MEDIA_ROOT && !(dir in prev) && !custom);
          if (!follows) continue;
          if (!value || value === config.MEDIA_ROOT && config[dir] === childPath(value, name)) {
            delete next[dir];
          } else {
            next[dir] = childPath(value, name);
          }
        }
      }
      if (newVal === current && !(key in mediaDirs && next.MEDIA_ROOT)) delete next[key];
      else (next as Record<string, unknown>)[key] = newVal;
      return next;
    });
    setSaved(false);
  }, [config, preserveExistingPaths]);

  const handleSave = useCallback(async () => {
    if (Object.keys(dirty).length === 0) return;
    setError(null); setSaved(false);
    try {
      const changes = { ...dirty };
      if (preserveExistingPaths && config) {
        // 首次设置时把未改动的旧路径也提交，避免服务器重新生成自定义目录。
        for (const dir of Object.keys(mediaDirs) as (keyof typeof mediaDirs)[]) {
          changes[dir] = dirty[dir] ?? config[dir];
        }
      }
      const updated = await api.updateConfig(changes);
      setConfig(updated); setDirty({}); setSaved(true);
      setTimeout(() => setSaved(false), 2000);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed');
    }
  }, [dirty, config, preserveExistingPaths]);

  const draft = config && { ...config, ...dirty };
  return { config: draft, loading, error, dirty, saved, handleChange, handleSave };
}
