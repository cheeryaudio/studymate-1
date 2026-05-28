// 简化"红箭头领头删除"动效的父级状态管理。
//
//   const { deletingId, trigger } = useDeleteAnim<string>(async (id) => {
//     await api.delete(id);
//   });
//   // 然后：
//   trigger(item.id);                 // setDeletingId(id) 后 350ms 才调 doDelete
//   <SlideOutOnDelete deleting={deletingId === item.id}>...</SlideOutOnDelete>
import { useCallback, useState } from 'react';

const ANIM_MS = 350;

export function useDeleteAnim<TId>(doDelete: (id: TId) => void | Promise<void>) {
  const [deletingId, setDeletingId] = useState<TId | null>(null);

  const trigger = useCallback(
    (id: TId) => {
      setDeletingId(id);
      window.setTimeout(() => {
        void (async () => {
          try {
            await doDelete(id);
          } finally {
            setDeletingId((cur) => (cur === id ? null : cur));
          }
        })();
      }, ANIM_MS);
    },
    [doDelete],
  );

  return { deletingId, trigger };
}
