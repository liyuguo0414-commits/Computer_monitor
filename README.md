# 自在星球 · 任务栏监控（独立版）

单文件、只保留任务栏硬件监控功能。不依赖 iGameCenter 运行（若本机装了 iGameCenter，会复用它的 HWiNFO 通道读 CPU/GPU/内存温度，读不到时自动降级）。

## 运行

双击 `ZizaiMonitor.exe`（会弹一次 UAC：读取硬件传感器需要管理员权限）。

## 交互

- **左键按住拖动**：监控条可拖到屏幕任意位置（绝对定位，位置会记住；横竖切换也保持位置）
- **左键快速单击**：横排单行 ⇄ 竖排卡片 切换
- **右键**：设置菜单
  - 监控内容：CPU 性能 / GPU 性能 / 内存性能 / 当前网速（勾选）
  - 布局：横排 / 竖排
  - 位置：靠左 / 居中 / 靠右（一键归位，之后仍可自由拖拽）
  - 刷新间隔：1 / 2 / 5 秒
  - 开机自启 / 退出

## 显示内容

- 横排：贴合任务栏的圆角胶囊，背景色自动取任务栏底色，文字按亮度自适应深浅
- 竖排：深色圆角监控卡片（带柔和阴影），每项独立配色图标 + 负载条 + 主/副读数
- 4K/高缩放（200%）下原生高清渲染（2 倍超采样）

## 数据来源

- GPU 频率/温度/占用：`nvidia-smi`（1 秒一次，总是覆盖旧值）为主；本机有 iGameCenter 时用其 HWiNFO 通道同取一份
- CPU 温度/频率：iGameCenter 的 HWiNFO 通道（`CoreTemp` / `CoreClockValue`，1 秒一次）；无桥接时用 Windows 性能计数器 `% Processor Performance` × 基础频率估算
- CPU 占用 / 内存占用 / 网速：psutil（0.5 秒一次）
- 内存温度：iGameCenter 的 HWiNFO 通道（`DRAMLoadInfo.Temp`）
- 所有温度/频率读数超过 6 秒未刷新时自动隐藏，不显示过期假值

## 配置

`%APPDATA%\ZizaiMonitor\settings.json`；调试日志在同目录 `debug.log`。

## 源码

`app/`（zm_core.py 传感器、zizai_monitor2.py Win32 悬浮层），PyInstaller 单文件打包，构建脚本为 `ZizaiMonitor.spec`。
