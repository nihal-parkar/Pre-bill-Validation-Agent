/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      fontFamily: { sans: ['"IBM Plex Sans"', 'system-ui', '-apple-system', 'Segoe UI', 'Roboto', 'sans-serif'] },
      colors: {
        navy: { 950: '#071629', 900: '#0B1F3A', 800: '#122A4D', 700: '#1B3A66', 600: '#2A4D82' },
        brand: { 50: '#EEF4FF', 100: '#DCE8FD', 200: '#BCD2FA', 500: '#2F6FE4', 600: '#1D5FD1', 700: '#184DAA' },
        canvas: '#F5F7FA',
        line: '#E3E8EF',
        ink: { DEFAULT: '#111C2E', soft: '#4A5A72', mute: '#7A889C' },
      },
      boxShadow: { card: '0 1px 2px rgba(11,31,58,.05)', pop: '0 12px 32px rgba(11,31,58,.18)' },
    },
  },
  plugins: [],
}
