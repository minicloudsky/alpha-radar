import type { ThemeConfig } from 'antd'
import { theme } from 'antd'

/** Tech dark console — charcoal + electric teal (not purple / cream / broadsheet). */
export const darkTheme: ThemeConfig = {
  algorithm: theme.darkAlgorithm,
  token: {
    colorPrimary: '#14b8a6',
    colorInfo: '#38bdf8',
    colorSuccess: '#34d399',
    colorWarning: '#fbbf24',
    colorError: '#f87171',
    colorBgBase: '#0b1220',
    colorBgContainer: '#111a2b',
    colorBgElevated: '#162033',
    colorBorder: '#243247',
    colorBorderSecondary: '#1c2a3d',
    colorText: '#e8eef7',
    colorTextSecondary: '#94a3b8',
    colorTextTertiary: '#64748b',
    borderRadius: 8,
    fontFamily:
      '"IBM Plex Sans", "PingFang SC", "Noto Sans SC", sans-serif',
    fontFamilyCode: '"IBM Plex Mono", ui-monospace, monospace',
    fontSize: 14,
  },
  components: {
    Layout: {
      siderBg: '#0a101c',
      headerBg: 'transparent',
      bodyBg: 'transparent',
    },
    Menu: {
      darkItemBg: 'transparent',
      darkSubMenuItemBg: 'transparent',
      darkItemSelectedBg: 'rgba(20, 184, 166, 0.16)',
      darkItemHoverBg: 'rgba(255,255,255,0.04)',
    },
    Table: {
      headerBg: '#0f1726',
      rowHoverBg: 'rgba(20, 184, 166, 0.06)',
    },
    Card: {
      colorBgContainer: 'rgba(17, 26, 43, 0.92)',
    },
  },
}
