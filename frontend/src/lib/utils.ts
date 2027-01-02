import { clsx, type ClassValue } from "clsx"
import { twMerge } from "tailwind-merge"

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs))
}

export function episodeRangeTotal(range?: number[]): number {
  if (range?.length !== 2) return 0;
  const [start, end] = range;
  return Number.isInteger(start) && Number.isInteger(end) && start > 0 && end >= start
    ? end - start + 1
    : 0;
}
