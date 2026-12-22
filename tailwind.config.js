module.exports = {
  content: [
    './templates/**/*.html',
    './apps/**/templates/**/*.html',
    './apps/**/*.py',
    './static/js/**/*.js',
  ],
  theme: {
    extend: {
      colors: {
        primary: {
          50: '#f0fdfa',
          100: '#ccfbf1',
          200: '#99f6e4',
          300: '#5eead4',
          400: '#2dd4bf',
          500: 'var(--brand-color-500)',
          600: 'var(--brand-color-600)',
          700: 'var(--brand-color-700)',
          800: '#115e59',
          900: '#134e4a',
        },
      },
    },
  },
};