// 路由切换时的"红箭头领路"动画：
// 从屏幕下方飞入 → 中心放大 → 从顶部冲出，期间新页面在下层正常 mount。
// SVG 形状取自 logo 中央的红三角（V 形顶点 + 底部凹口），主色 #c80000。
import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';

const DURATION_MS = 650;

export function PageTransition() {
  const location = useLocation();
  const [active, setActive] = useState(false);
  const prevPath = useRef(location.pathname);
  const firstMount = useRef(true);

  useEffect(() => {
    // 首次 mount 不触发（避免刷新页面看到一次扫屏）
    if (firstMount.current) {
      firstMount.current = false;
      prevPath.current = location.pathname;
      return;
    }
    if (prevPath.current === location.pathname) return;
    prevPath.current = location.pathname;
    setActive(true);
    const t = setTimeout(() => setActive(false), DURATION_MS);
    return () => clearTimeout(t);
  }, [location.pathname]);

  if (!active) return null;

  return (
    <div
      className="page-transition-overlay"
      // 用 key 确保每次都重新触发 animation
      key={location.pathname}
      aria-hidden
    >
      <svg
        viewBox="0 0 100 100"
        className="page-transition-arrow"
        xmlns="http://www.w3.org/2000/svg"
      >
        <defs>
          <filter id="pt-glow" x="-50%" y="-50%" width="200%" height="200%">
            <feGaussianBlur stdDeviation="2" result="blur" />
            <feMerge>
              <feMergeNode in="blur" />
              <feMergeNode in="SourceGraphic" />
            </feMerge>
          </filter>
        </defs>
        {/* 红三角：顶尖向上 (50,8) / 右下 (92,90) / 中底凹 (50,72) / 左下 (8,90) */}
        <polygon
          points="50,8 92,90 50,72 8,90"
          fill="#c80000"
          stroke="#ffffff"
          strokeWidth="2"
          strokeLinejoin="round"
          filter="url(#pt-glow)"
        />
      </svg>
    </div>
  );
}
