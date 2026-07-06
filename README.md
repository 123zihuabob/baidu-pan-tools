# 百度网盘分享文件批量保存工具

一键批量保存百度网盘分享链接中的所有文件到自己的网盘，保持原有文件夹结构。

## 安装

```bash
pip install playwright
playwright install chromium
```

## 使用

```bash
python baidu_pan_batch_save.py <分享链接> <提取码> [选项]
```

### 示例

```bash
# 基本用法（自动用分享根文件夹名作为目标路径）
python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12"

# 指定保存到网盘中的位置
python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12" --dest "/学习资料"

# 自定义转存间隔（秒）
python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12" --delay 5
```

### 参数说明

| 参数 | 必填 | 说明 |
|------|------|------|
| `share_url` | 是 | 百度网盘分享链接 |
| `password` | 是 | 分享提取码 |
| `--dest` | 否 | 保存到的网盘目标路径（默认自动使用分享根文件夹名） |
| `--delay` | 否 | 每次转存间隔秒数（默认 3.5） |
| `--profile` | 否 | Edge 浏览器 profile 目录（默认 `D:\tmp\baidu_pan_profile`） |

## 工作原理

1. Playwright 启动 Edge 浏览器（使用独立 profile，不影响你的正常浏览器）
2. 用户在浏览器窗口中手动登录百度网盘（微信扫码、手机号等均可）
3. 登录成功后脚本自动执行：
   - 验证分享密码
   - 列出分享中的所有文件和文件夹
   - 在网盘中创建目标文件夹
   - 逐个转存每个文件/文件夹
4. 如遇 `errno=12`（重复转存检测），自动深入子目录逐个转存内容

## 已知限制

- 需要手动登录：Edge v150+ 的 App-Bound Encryption 阻止了自动 cookie 提取
- 登录后会持久化在 profile 中，下次使用无需重新登录
- 免费用户可能有转存次数/容量限制
- 大量文件转存时建议适当增大 `--delay`
