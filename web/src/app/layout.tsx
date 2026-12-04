import type { Metadata, Viewport } from "next";
import { Inter, JetBrains_Mono } from "next/font/google";
import "./globals.css";
import Script from "next/script";

/**
 * Typeface. Until this existed the app declared no font at all and fell through
 * to `system-ui`, which is a different typeface on every operating system — so
 * the product had no typographic identity to be consistent about. `next/font`
 * self-hosts the files at build time (no request to a third party at runtime,
 * no layout shift) and exposes each family as a CSS custom property that
 * globals.css reads through --font-sans / --font-mono.
 *
 * `display: "swap"` so text is readable while the face loads rather than
 * invisible.
 */
const inter = Inter({
  subsets: ["latin"],
  variable: "--font-inter",
  display: "swap",
});

/** Formulas, coordinates and every compared number. Slashed zero, and digits
 *  that hold their column — the whole reason a KPI table is legible. */
const jetbrainsMono = JetBrains_Mono({
  subsets: ["latin"],
  variable: "--font-mono-stack",
  display: "swap",
});

export const metadata: Metadata = {
  title: "Passive House Copilot — Passive House Analysis",
  description:
    "Upload a PHPP workbook. Ask anything. Every number traces to its cell or standard.",
};

/**
 * `viewport-fit: "cover"` lets the layout reach under a notch, which is the
 * precondition for `env(safe-area-inset-*)` to return anything but zero — the
 * composer and the mobile drawer both pad themselves with it.
 *
 * `themeColor` fills the browser chrome around the page. Two entries, one per
 * colour scheme, matching --surface exactly; without them a dark page keeps a
 * white address bar on mobile.
 */
export const viewport: Viewport = {
  width: "device-width",
  initialScale: 1,
  viewportFit: "cover",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#FFFFFF" },
    { media: "(prefers-color-scheme: dark)", color: "#0C1019" },
  ],
};

/**
 * Rendered per request, not at build time — that is the whole point of the
 * script tag below.
 *
 * `NEXT_PUBLIC_*` is inlined by the compiler, so a backend URL supplied that way
 * is frozen into the bundle: the same image could not serve dev and main, and on
 * Render it could not be supplied at all (its blueprints have no Docker build
 * args — checked against the spec, 2026-08-23). So the backend's public origin
 * arrives as an ordinary runtime variable, `PLATFORM_API_BASE`, and is handed to the
 * client here. One image, any environment; durable conversation jobs do not
 * require a proxy hop to hold an open response.
 *
 * The same injected script also applies the theme class before first paint:
 * localStorage "platform-theme" (light | dark | system), with the OS preference as
 * the fallback. The CSS only knows one selector — :root.dark — so the whole
 * token set flips without a flash of the wrong theme.
 */
export const dynamic = "force-dynamic";

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  // JSON.stringify escapes the value, so a malformed variable cannot break out
  // of the string literal and inject script.
  const apiBase = JSON.stringify(process.env.PLATFORM_API_BASE ?? "");
  return (
    // `suppressHydrationWarning` on <html>, and ONLY on <html>. The script below
    // adds a `dark` class to this element before React hydrates — that is the
    // whole point of it, since a theme applied after hydration is a white flash
    // on every load — so the DOM legitimately carries an attribute the server's
    // HTML did not. React cannot know that is intentional; this is how it is told,
    // and it is scoped to the one element where the pre-paint script writes.
    <html
      lang="es"
      suppressHydrationWarning
      className={`${inter.variable} ${jetbrainsMono.variable}`}
    >
      <head>
        {/* `next/script` with `beforeInteractive`, not a bare <script>. React 19
            warns that "scripts inside React components are never executed when
            rendering on the client" — true, and for THIS script it must not be:
            it has to run before hydration or the theme flashes and
            `window.__PLATFORM_API_BASE__` is undefined on the first read. The root
            layout is always server-rendered so the raw tag did work, but the
            supported way to say "before any hydration" is this strategy, and it
            says it to the framework rather than to a reader of the diff. */}
        <Script
          id="platform-boot"
          strategy="beforeInteractive"
          dangerouslySetInnerHTML={{
            __html: `window.__PLATFORM_API_BASE__=${apiBase};
(function(){
  try {
    var t = localStorage.getItem('platform-theme') || 'system';
    var dark = t === 'dark' || (t === 'system' && window.matchMedia('(prefers-color-scheme: dark)').matches);
    document.documentElement.classList.toggle('dark', dark);
  } catch (e) {}
})();`,
          }}
        />
      </head>
      <body>{children}</body>
    </html>
  );
}
