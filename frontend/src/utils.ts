import { clsx, type ClassValue } from 'clsx';
import { twMerge } from 'tailwind-merge';

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

export function calculateSpread(h: number | undefined, d: number | undefined, a: number | undefined): string {
  if (!h || !d || !a) return '-';
  const margin = (1/h + 1/d + 1/a) - 1;
  return (margin * 100).toFixed(2) + '%';
}
