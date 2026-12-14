import type { Metadata, Viewport } from "next";
import { PwaInstallPrompt } from "@/components/pwa-install-prompt";
import "./globals.css";
import "./arcade.css";
import "./release.css";
import "./release-lobby.css";
import "./release-pages.css";
import "./release-challenges.css";
import "./release-player-pages.css";
import "./release-roulette.css";
import "./release-funds.css";
import "./release-arena.css";
import "./release-reference.css";

export const metadata: Metadata = {
  title: "SNICKZ — سنيكس",
  description: "لعبة سنيكس العربية التنافسية — العب واجمع النجوم وتنافس في الحلبة.",
  applicationName: "SNICKZ",
  manifest: "/manifest.webmanifest",
  appleWebApp: {
    capable: true,
    statusBarStyle: "black-translucent",
    title: "SNICKZ",
  },
  formatDetection: {
    telephone: false,
  },
  icons: {
    icon: "/favicon.svg",
    shortcut: "/favicon.svg",
    apple: "/icons/apple-touch-icon.png",
  },
};

export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: "#080710",
};

export default function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  return (
    <html lang="ar" dir="rtl">
      <head>
        <meta name="apple-mobile-web-app-capable" content="yes" />
      </head>
      <body className="antialiased">
        {children}
        <PwaInstallPrompt />
      </body>
    </html>
  );
}
