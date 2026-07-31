// ESLint 扁平配置。刻意保守：只开「会咬人」的规则。
//
// 为什么值得加：本项目出过一次典型的 effect 顺序 bug（样式 effect 先于重建 effect 跑，
// 拿到已 remove 的 d3 selection，整片画布空白）。react-hooks 的 exhaustive-deps 正是
// 这一类问题的第一道网。tsc 管不了 hooks 语义，所以 tsc 干净 ≠ 没这类问题。
import js from '@eslint/js';
import globals from 'globals';
import tseslint from 'typescript-eslint';
import reactHooks from 'eslint-plugin-react-hooks';

export default tseslint.config(
  {
    ignores: [
      'dist',
      'node_modules',
      'public',
      'scripts',
      'eslint.config.js',
      'vite.config.ts',
      'vitest.config.ts',
    ],
  },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  {
    files: ['**/*.{ts,tsx}'],
    languageOptions: {
      ecmaVersion: 2022,
      globals: { ...globals.browser, ...globals.es2021 },
    },
    plugins: { 'react-hooks': reactHooks },
    rules: {
      ...reactHooks.configs.recommended.rules,
      // 存量 any 太多，单独一轮再收；先别让 CI 一上来就红成一片
      '@typescript-eslint/no-explicit-any': 'off',
      '@typescript-eslint/no-unused-vars': [
        'warn',
        { argsIgnorePattern: '^_', varsIgnorePattern: '^_' },
      ],
      // 这两条才是加 eslint 的主要理由
      'react-hooks/rules-of-hooks': 'error',
      'react-hooks/exhaustive-deps': 'warn',
      'no-empty': ['error', { allowEmptyCatch: true }],
      // react-hooks v7 带来的 compiler era 规则：命中 30 处存量（几乎全是
      // "effect 里同步 setState"）。它们指出的是真问题，但一次性改 30 个页面
      // 属于独立一轮重构；先降成 warn 让 CI 能立起来，别用 disable 把它藏掉。
      'react-hooks/set-state-in-effect': 'warn',
      'react-hooks/refs': 'warn',
      'react-hooks/purity': 'warn',
      'react-hooks/immutability': 'warn',
      '@typescript-eslint/no-unused-expressions': 'warn',
    },
  },
);
