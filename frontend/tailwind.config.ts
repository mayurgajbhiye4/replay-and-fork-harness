import type { Config } from 'tailwindcss';

export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: {
        display: ['"Space Grotesk"', 'system-ui', 'sans-serif'],
        sans: ['"Space Grotesk"', 'system-ui', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      colors: {
        canvas: '#FAF9F5',
        paper: '#FFFFFF',
        bone: '#FCFCFA',
        ink: '#111111',
        volt: '#E2FF00',
        limepop: '#E2FF00',
        emeraldpop: '#22C55E',
        amberpop: '#FACC15',
        skypop: '#5B9BF8',
        coralpop: '#DC3545',
        cyanpop: '#67E8F9',
        lavenderpop: '#C4B5FD',
        concrete: '#E5E2D9',
      },
      boxShadow: {
        brutal: '4px 4px 0px #111111',
        'brutal-sm': '3px 3px 0px #111111',
        'brutal-lg': '5px 5px 0px #111111',
      },
    },
  },
  plugins: [],
} satisfies Config;
