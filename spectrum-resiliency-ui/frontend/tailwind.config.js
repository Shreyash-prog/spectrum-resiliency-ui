/** @type {import('tailwindcss').Config} */
const v = (name) => `rgb(var(--${name}) / <alpha-value>)`
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  // dark: styles apply in dark theme and inside the dark band (.on-dark) in light theme
  darkMode: ['variant', '&:is(.dark *, .on-dark *)'],
  theme: {
    extend: {
      fontFamily: {
        sans: ['"Plus Jakarta Sans Variable"', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono Variable"', 'ui-monospace', 'monospace'],
      },
      colors: {
        bg: v('bg'), surface: v('surface'), raised: v('raised'), sunken: v('sunken'),
        line: v('line'), 'line-strong': v('line-strong'),
        ink: v('ink'), 'ink-2': v('ink-2'), 'ink-3': v('ink-3'),
        brand: { 50: v('brand-50'), 100: v('brand-100'), 400: v('brand-400'), 500: v('brand-500'), 600: v('brand-600'), 700: v('brand-700') },
        navy: { 700: v('brand-600'), 800: v('hero'), 900: v('hero'), 950: v('hero') },     // the active palette's deep tone, never black
        ok: v('ok'), warn: v('warn'), bad: v('bad'), info: v('info'),
      },
      boxShadow: {
        card: '0 1px 2px rgb(15 23 42 / 0.04), 0 1px 3px rgb(15 23 42 / 0.06)',
        lift: '0 8px 24px -6px rgb(15 23 42 / 0.16), 0 2px 6px rgb(15 23 42 / 0.06)',
        glow: '0 0 0 4px rgb(var(--brand-500) / 0.18)',
      },
      borderRadius: { xl: '0.875rem', '2xl': '1.125rem' },
      keyframes: {
        shimmer: { '100%': { transform: 'translateX(100%)' } },
        'fade-up': { from: { opacity: 0, transform: 'translateY(6px)' }, to: { opacity: 1, transform: 'none' } },
        'page-in': { from: { opacity: 0.35 }, to: { opacity: 1 } },
        stripes: { from: { backgroundPosition: '0 0' }, to: { backgroundPosition: '40px 0' } },
        pop: { from: { opacity: 0, transform: 'translateY(-4px) scale(.97)' }, to: { opacity: 1, transform: 'none' } },
      },
      animation: {
        shimmer: 'shimmer 1.6s infinite',
        'fade-up': 'fade-up .28s cubic-bezier(.2,.8,.2,1) both',
        'page-in': 'page-in .2s ease-out',
        stripes: 'stripes 1.2s linear infinite',
        pop: 'pop .2s cubic-bezier(.22,1,.36,1) both',
      },
    },
  },
  plugins: [],
}
