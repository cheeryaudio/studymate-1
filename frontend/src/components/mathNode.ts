// tiptap Math 节点：MathInline / MathBlock。
// 存储里只保留 <span data-latex="..."> 或 <div data-latex="...">；
// 渲染时 NodeView 用 katex 实时渲染显示，双击切到编辑模式改源码。
import { Node, mergeAttributes, type NodeViewRenderer } from '@tiptap/core';
import katex from 'katex';

interface MathAttrs {
  latex: string;
}

function createNodeView(displayMode: boolean): NodeViewRenderer {
  return ({ node, editor, getPos }) => {
    const dom = document.createElement(displayMode ? 'div' : 'span');
    dom.classList.add(displayMode ? 'math-block' : 'math-inline');
    dom.contentEditable = 'false';
    dom.dataset.latex = node.attrs.latex || '';

    const render = (latex: string) => {
      dom.dataset.latex = latex;
      try {
        katex.render(latex || '\\textcolor{gray}{\\text{(空)}}', dom, {
          displayMode,
          throwOnError: false,
          errorColor: '#ef4444',
        });
      } catch {
        dom.textContent = latex;
      }
    };

    render(node.attrs.latex || '');

    const startEdit = (e: Event) => {
      e.preventDefault();
      if (!editor.isEditable) return;
      const current = (node.attrs.latex as string) || '';
      const next = window.prompt(
        displayMode ? '编辑公式（LaTeX，例：\\sum_{i=1}^n x_i）' : '编辑行内公式（LaTeX，例：x^2）',
        current,
      );
      if (next === null) return;
      const pos = typeof getPos === 'function' ? getPos() : null;
      if (pos == null) return;
      editor
        .chain()
        .focus()
        .command(({ tr }) => {
          tr.setNodeMarkup(pos, undefined, { latex: next });
          return true;
        })
        .run();
    };

    dom.addEventListener('dblclick', startEdit);
    dom.title = '双击编辑公式';

    return {
      dom,
      update(updated) {
        if (updated.type.name !== node.type.name) return false;
        if (updated.attrs.latex === node.attrs.latex) return true;
        render(updated.attrs.latex || '');
        return true;
      },
      stopEvent: () => true,
      ignoreMutation: () => true,
      destroy: () => {
        dom.removeEventListener('dblclick', startEdit);
      },
    };
  };
}

const sharedAttrs = {
  addAttributes() {
    return {
      latex: {
        default: '',
        parseHTML: (element: HTMLElement) =>
          element.getAttribute('data-latex') ?? element.textContent ?? '',
        renderHTML: (attrs: MathAttrs) => ({ 'data-latex': attrs.latex ?? '' }),
      },
    };
  },
};

export const MathInline = Node.create({
  name: 'mathInline',
  group: 'inline',
  inline: true,
  atom: true,
  selectable: true,
  marks: '',

  ...sharedAttrs,

  parseHTML() {
    return [{ tag: 'span.math-inline' }, { tag: 'span[data-math="inline"]' }];
  },

  renderHTML({ HTMLAttributes }) {
    return ['span', mergeAttributes(HTMLAttributes, { class: 'math-inline' })];
  },

  // AI polish / 文本提取时把公式当 source code 暴露
  renderText({ node }) {
    return `$${node.attrs.latex || ''}$`;
  },

  addNodeView() {
    return createNodeView(false);
  },

  addInputRules() {
    // 输入 `$...$` 后自动转 inline math（光标紧跟在右 $ 后）
    return [
      {
        find: /\$([^$\n]+)\$$/,
        handler: ({ range, match, chain }) => {
          const latex = match[1];
          if (!latex) return;
          chain()
            .deleteRange(range)
            .insertContent({ type: 'mathInline', attrs: { latex } })
            .run();
        },
      },
    ];
  },
});

export const MathBlock = Node.create({
  name: 'mathBlock',
  group: 'block',
  atom: true,
  selectable: true,
  defining: true,

  ...sharedAttrs,

  parseHTML() {
    return [{ tag: 'div.math-block' }, { tag: 'div[data-math="block"]' }];
  },

  renderHTML({ HTMLAttributes }) {
    return ['div', mergeAttributes(HTMLAttributes, { class: 'math-block' })];
  },

  renderText({ node }) {
    return `$$${node.attrs.latex || ''}$$`;
  },

  addNodeView() {
    return createNodeView(true);
  },

  addInputRules() {
    // 输入 `$$...$$` 后自动转 block math
    return [
      {
        find: /\$\$([^$\n]+)\$\$$/,
        handler: ({ range, match, chain }) => {
          const latex = match[1];
          if (!latex) return;
          chain()
            .deleteRange(range)
            .insertContent({ type: 'mathBlock', attrs: { latex } })
            .run();
        },
      },
    ];
  },
});
