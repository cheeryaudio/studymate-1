// 将 pdf.js worker 复制到 public，构建后固定为 /pdf.worker.min.mjs（避免 /assets 哈希与 nginx MIME 问题）
import { copyFileSync, mkdirSync } from 'fs';
import { dirname, join } from 'path';
import { fileURLToPath } from 'url';

const root = join(dirname(fileURLToPath(import.meta.url)), '..');
const src = join(root, 'node_modules/pdfjs-dist/build/pdf.worker.min.mjs');
const destDir = join(root, 'public');
const dest = join(destDir, 'pdf.worker.min.mjs');

mkdirSync(destDir, { recursive: true });
copyFileSync(src, dest);
console.log('copied pdf.worker.min.mjs -> public/');
