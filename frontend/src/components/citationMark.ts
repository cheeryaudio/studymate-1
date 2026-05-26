// TipTap Mark：保留 [N] 引用标号的 span 包装（class=cite-mark, data-cite, title）
import { Mark, mergeAttributes } from '@tiptap/core';

export interface CitationAttrs {
  cite: number | null;
  title: string | null;
}

export const Citation = Mark.create({
  name: 'citation',
  inclusive: false,

  addAttributes() {
    return {
      cite: {
        default: null,
        parseHTML: (element) => {
          const v = element.getAttribute('data-cite');
          return v ? Number(v) : null;
        },
        renderHTML: (attrs) =>
          attrs.cite == null ? {} : { 'data-cite': String(attrs.cite) },
      },
      title: {
        default: null,
        parseHTML: (element) => element.getAttribute('title'),
        renderHTML: (attrs) => (attrs.title ? { title: attrs.title } : {}),
      },
    };
  },

  parseHTML() {
    return [
      {
        tag: 'span.cite-mark',
      },
    ];
  },

  renderHTML({ HTMLAttributes }) {
    return [
      'span',
      mergeAttributes(HTMLAttributes, { class: 'cite-mark' }),
      0,
    ];
  },
});
