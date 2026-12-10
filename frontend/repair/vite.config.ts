import {defineConfig} from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig(({mode}) => ({
  plugins: [react()],
  server: {host: '127.0.0.1', port: 5174, strictPort: true},
  ...(mode === 'django' ? {
    base: '/static/repair/react/',
    build: {
      outDir: '../../static/repair/react',
      emptyOutDir: false,
      rollupOptions: {output: {entryFileNames: 'app.js', assetFileNames: 'app.[ext]'}},
    },
  } : {}),
}))
