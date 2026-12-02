// @vitest-environment jsdom
import { act, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { axiosInstance } from '../api/transport';
import { useToastStore } from '../stores/toastStore';
import { WorkspaceChatDock, type DockContext } from './WorkspaceChatDock';
import { WritingWorkspace } from './WritingWorkspace';

const workspaceId = 'workspace-1';
function WritingTab() {
  const [context, setContext] = useState<DockContext | null>(null);
  return <>
    <WritingWorkspace workspaceId={workspaceId} onContextChange={setContext} />
    <WorkspaceChatDock workspaceId={workspaceId} context={context} />
  </>;
}

describe('Markdown dropped on the writing tab’s chat dock', () => {
  const originalAdapter = axiosInstance.defaults.adapter;
  let host: HTMLDivElement;
  let root: ReturnType<typeof createRoot>;
  const list = vi.fn();
  const upload = vi.fn();

  beforeEach(async () => {
    vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
    host = document.createElement('div');
    root = createRoot(host);
    list.mockReset().mockReturnValue({ items: [] });
    upload.mockReset();
    // Replace only the HTTP boundary so multipart encoding and error toasts are real.
    axiosInstance.defaults.adapter = async (config) => {
      let data;
      if (config.method === 'get' && config.url === '/api/documents') data = list(config.params.workspace_id);
      else if (config.method === 'post' && config.url === '/api/documents/upload') data = upload(config.data);
      else if (config.url === `/api/workspaces/${workspaceId}/ensure-chat`) data = {};
      else throw new Error(`Unexpected request: ${config.url}`);
      return { data, status: 200, statusText: 'OK', headers: {}, config };
    };
    await act(async () => root.render(<WritingTab />));
  });

  afterEach(() => {
    act(() => root.unmount());
    axiosInstance.defaults.adapter = originalAdapter;
    useToastStore.setState({ items: [] });
    vi.unstubAllGlobals();
  });

  async function drop(file: File) {
    const target = host.querySelector('textarea')!;
    for (const type of ['dragover', 'drop']) {
      const event = Object.assign(new Event(type, { bubbles: true, cancelable: true }), {
        dataTransfer: { types: ['Files'], files: [file] },
      });
      await act(async () => { target.dispatchEvent(event); });
      expect(event.defaultPrevented).toBe(true);
    }
  }

  it('uploads the original file and shows it in the previously empty document list', async () => {
    const doc = { id: 'doc-1', workspace_id: workspaceId, title: 'Field notes' };
    upload.mockImplementation(() => {
      list.mockReturnValue({ items: [doc] });
      return doc;
    });
    const file = new File(['# Heading\n\nPlain Markdown.'], 'Field notes.md', { type: 'text/plain' });
    await drop(file);

    expect(upload).toHaveBeenCalledTimes(1);
    const form: FormData = upload.mock.calls[0][0];
    expect(form.get('workspace_id')).toBe(workspaceId);
    expect(form.get('file')).toBe(file);
    expect(form.get('title')).toBe(doc.title);
    expect(host.querySelector('.writing-sidebar')?.textContent).toContain(doc.title);
    expect(list.mock.calls).toEqual([[workspaceId], [workspaceId]]);
    expect(useToastStore.getState().items.map(t => t.type)).toEqual(['success']);
  });

  it('shows the server error on rejection without a success message or list refresh', async () => {
    upload.mockImplementation(() => {
      throw Object.assign(new Error('Bad Request'), {
        response: { status: 400, data: { detail: '上传文件为空' } },
      });
    });
    await drop(new File([], 'Empty.md', { type: 'text/plain' }));

    expect(upload).toHaveBeenCalledTimes(1);
    expect(list.mock.calls).toEqual([[workspaceId]]);
    expect(useToastStore.getState().items).toMatchObject([{ type: 'error', message: '上传文件为空' }]);
    expect(host.textContent).not.toContain('已导入文档');
    expect(host.textContent).not.toContain('导入中…');
  });
});
