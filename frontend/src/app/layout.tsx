import type { Metadata } from 'next';
import './globals.css';

export const metadata: Metadata = {
  title: 'BETCOMPARE — Porównanie kursów bukmacherskich',
  description: 'Porównanie kursów piłkarskich z wielu bukmacherów (scraping backend + Next.js UI).',
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="pl">
      <body className="antialiased">{children}</body>
    </html>
  );
}
