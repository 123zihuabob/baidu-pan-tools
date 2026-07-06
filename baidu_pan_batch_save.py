#!/usr/bin/env python3
"""
百度网盘分享文件批量保存工具

通过 Playwright 控制 Edge 浏览器，自动将百度网盘分享链接中的文件
逐个保存到自己的网盘，保持原有文件夹结构。

用法:
    python baidu_pan_batch_save.py <分享链接> <提取码> [--dest <目标路径>] [--delay <间隔秒数>]

示例:
    python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12"
    python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12" --dest "/学习资料"
    python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12" --delay 5

工作原理:
    1. Playwright 启动 Edge 浏览器（使用临时 profile，不影响你的浏览器）
    2. 用户在浏览器窗口中手动登录百度网盘（微信扫码/手机号等）
    3. 脚本自动通过 API 验证分享密码、列出文件、逐个转存
    4. 对于 errno=12（重复转存）的文件夹，自动深入子目录逐个转存内容

依赖:
    pip install playwright
    playwright install chromium

已知限制:
    - 需要手动登录（Edge v150+ 的 App-Bound Encryption 阻止了 cookie 提取）
    - 免费用户可能有转存次数/容量限制
    - 大文件夹转存可能较慢（每个间隔 3.5 秒防止限速）
"""
import argparse
import json
import re
import sys
import time
from playwright.sync_api import sync_playwright


PROFILE_DIR = "D:\\tmp\\baidu_pan_profile"

BATCH_SAVE_JS = r"""
(async function() {
    var SURL = arguments[0];
    var PWD = arguments[1];
    var DEST_PATH = arguments[2];
    var DELAY_MS = arguments[3];
    var log = [];

    // --- A. Get bdstoken (login check) ---
    var bdstoken = '';
    try {
        var r = await fetch('/api/gettemplatevariable?fields=["bdstoken"]');
        var d = await r.json();
        bdstoken = d.result?.bdstoken || '';
    } catch(e) {}
    if (!bdstoken) return JSON.stringify({error: 'Not logged in (no bdstoken)'});
    log.push('Login OK');

    // --- B. Verify share password ---
    var vb = new URLSearchParams();
    vb.append('pwd', PWD); vb.append('vcode', ''); vb.append('vcode_str', '');
    var vr = await fetch('/share/verify?surl=' + SURL + '&bdstoken=' + bdstoken, {
        method: 'POST',
        headers: {'Content-Type': 'application/x-www-form-urlencoded'},
        body: vb.toString()
    });
    var vd = await vr.json();
    if (vd.errno !== 0) return JSON.stringify({error: 'Share password failed (errno=' + vd.errno + ')', log: log});
    log.push('Share password verified');

    var sekeyMatch = document.cookie.match(/BDCLND=([^;]+)/);
    var sekey = sekeyMatch ? decodeURIComponent(sekeyMatch[1]) : '';

    // --- C. Get shareid and uk ---
    var shareid, uk;
    var infoResp = await fetch('/s/1' + SURL, {redirect: 'manual'});
    var infoText = await infoResp.text();
    shareid = (infoText.match(/"shareid"\s*:\s*"?(\d+)"?/) || [])[1];
    uk = (infoText.match(/"share_uk"\s*:\s*"?(\d+)"?/) || [])[1]
      || (infoText.match(/"uk"\s*:\s*"?(\d+)"?/) || [])[1];
    if (!shareid || !uk) {
        var wxResp = await fetch('/share/wxlist?channel=weixin&version=2.2.2&clienttype=25&web=1&surl=' + SURL);
        var wxData = await wxResp.json();
        if (wxData.errno === 0 && wxData.data) { shareid = wxData.data.shareid; uk = wxData.data.uk; }
    }
    if (!shareid || !uk) return JSON.stringify({error: 'Cannot extract shareid/uk', log: log});
    log.push('shareid=' + shareid + ', uk=' + uk);

    // --- D. List share root ---
    var listUrl = '/share/list?uk=' + uk + '&shareid=' + shareid
        + '&order=other&desc=1&showempty=0&web=1&page=1&num=100&root=1&channel=chunlei&sekey=' + encodeURIComponent(sekey);
    var listResp = await fetch(listUrl);
    var listData = await listResp.json();
    if (listData.errno !== 0) return JSON.stringify({error: 'List root failed (errno=' + listData.errno + ')', log: log});

    var rootItems = listData.list;

    // If root has a single folder, descend into it
    var files = rootItems;
    var actualDest = DEST_PATH;
    if (rootItems.length === 1 && rootItems[0].isdir) {
        var rootFolder = rootItems[0];
        log.push('Share root is a single folder: ' + rootFolder.server_filename);
        if (!DEST_PATH) {
            actualDest = '/' + rootFolder.server_filename;
        }
        var subResp = await fetch('/share/list?uk=' + uk + '&shareid=' + shareid
            + '&order=other&desc=1&showempty=0&web=1&page=1&num=100&root=0&dir=' + encodeURIComponent(rootFolder.path)
            + '&channel=chunlei&sekey=' + encodeURIComponent(sekey));
        var subData = await subResp.json();
        if (subData.errno === 0) files = subData.list;
    } else if (!DEST_PATH) {
        actualDest = '/pan_share_' + SURL.substring(0, 8);
    }

    log.push('Destination: ' + actualDest);
    log.push('Found ' + files.length + ' items:');
    for (var fi = 0; fi < files.length; fi++) {
        var f = files[fi];
        log.push('  ' + (fi+1) + '. [' + (f.isdir?'DIR':'FILE') + '] ' + f.server_filename
            + (f.isdir ? '' : ' (' + (f.size/1024/1024).toFixed(1) + 'MB)'));
    }

    // --- E. Create destination folder ---
    var cb = new URLSearchParams();
    cb.append('path', actualDest); cb.append('isdir', '1'); cb.append('block_list', '[]');
    var cr = await fetch('/api/create?a=commit&bdstoken=' + bdstoken, {
        method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'}, body: cb.toString()
    });
    var crd = await cr.json();
    if (crd.errno === 0) log.push('Created folder: ' + actualDest);
    else if (crd.errno === -8) log.push('Folder exists: ' + actualDest);

    // --- F. Transfer each file ---
    var success = 0, skipped = 0, failed = 0, deepFixed = 0;

    async function transferItem(fsid, destPath) {
        var tb = new URLSearchParams();
        tb.append('fsidlist', JSON.stringify([fsid]));
        tb.append('path', destPath);
        var resp = await fetch('/share/transfer?shareid=' + shareid + '&from=' + uk
            + '&sekey=' + encodeURIComponent(sekey)
            + '&ondup=newcopy&async=0&channel=chunlei&web=1&bdstoken=' + bdstoken,
            {method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'}, body: tb.toString()});
        return await resp.json();
    }

    async function deepTransfer(folderPath, folderName, destPath) {
        // Create target folder
        var targetDir = destPath + '/' + folderName;
        var dcb = new URLSearchParams();
        dcb.append('path', targetDir); dcb.append('isdir', '1'); dcb.append('block_list', '[]');
        await fetch('/api/create?a=commit&bdstoken=' + bdstoken, {
            method: 'POST', headers: {'Content-Type': 'application/x-www-form-urlencoded'}, body: dcb.toString()
        });

        // List contents in the share
        var cr2 = await fetch('/share/list?uk=' + uk + '&shareid=' + shareid
            + '&root=0&dir=' + encodeURIComponent(folderPath)
            + '&order=other&desc=1&showempty=0&web=1&page=1&num=200&channel=chunlei&sekey=' + encodeURIComponent(sekey));
        var cd = await cr2.json();
        if (cd.errno !== 0 || !cd.list) return 0;

        var count = 0;
        for (var j = 0; j < cd.list.length; j++) {
            var sub = cd.list[j];
            var subResult = await transferItem(sub.fs_id, targetDir);
            if (subResult.errno === 0) {
                count++;
            } else if (subResult.errno === 12 && sub.isdir) {
                count += await deepTransfer(sub.path, sub.server_filename, targetDir);
            }
            if (j < cd.list.length - 1) await new Promise(function(r){setTimeout(r, DELAY_MS)});
        }
        return count;
    }

    for (var i = 0; i < files.length; i++) {
        var file = files[i], name = file.server_filename, fsid = file.fs_id;
        var tp = file.isdir ? 'DIR' : 'FILE';

        try {
            var result = await transferItem(fsid, actualDest);

            if (result.errno === 0) {
                log.push('[' + (i+1) + '/' + files.length + '] OK [' + tp + '] ' + name);
                success++;
            } else if (result.errno === 12 && file.isdir) {
                // Duplicate detection - try deep transfer
                log.push('[' + (i+1) + '/' + files.length + '] DUPLICATE [' + tp + '] ' + name + ' -> deep transferring contents...');
                var fixed = await deepTransfer(file.path, name, actualDest);
                log.push('  ... transferred ' + fixed + ' sub-items');
                if (fixed > 0) { deepFixed += fixed; success++; }
                else failed++;
            } else if (result.errno === 12 || result.errno === -33) {
                log.push('[' + (i+1) + '/' + files.length + '] SKIP [' + tp + '] ' + name + ' (exists)');
                skipped++;
            } else if (result.errno === 4) {
                log.push('[' + (i+1) + '/' + files.length + '] RATE_LIMIT [' + tp + '] ' + name);
                failed++;
                await new Promise(function(r){setTimeout(r, 10000)});
            } else {
                log.push('[' + (i+1) + '/' + files.length + '] FAIL(errno=' + result.errno + ') [' + tp + '] ' + name);
                failed++;
            }
        } catch(e) {
            log.push('[' + (i+1) + '/' + files.length + '] ERROR [' + tp + '] ' + name + ': ' + e.message);
            failed++;
        }
        if (i < files.length - 1) await new Promise(function(r){setTimeout(r, DELAY_MS)});
    }

    return JSON.stringify({
        success: success, skipped: skipped, failed: failed, deepFixed: deepFixed,
        total: files.length, dest: actualDest, log: log
    });
})()
"""


def extract_surl(share_url: str) -> str:
    m = re.search(r'/s/1([A-Za-z0-9_-]+)', share_url)
    if not m:
        raise ValueError(f"Invalid share URL: {share_url}")
    return m.group(1)


def main():
    parser = argparse.ArgumentParser(
        description="百度网盘分享文件批量保存工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
示例:
  python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12"
  python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12" --dest "/CFA资料"
  python baidu_pan_batch_save.py "https://pan.baidu.com/s/1AbCdEfG" "ab12" --delay 5
        """,
    )
    parser.add_argument("share_url", help="百度网盘分享链接")
    parser.add_argument("password", help="分享提取码")
    parser.add_argument("--dest", default="", help="保存到的目标路径 (默认: 自动使用分享根文件夹名)")
    parser.add_argument("--delay", type=float, default=3.5, help="每次转存间隔秒数 (默认: 3.5)")
    parser.add_argument("--profile", default=PROFILE_DIR, help="Edge profile 目录 (默认: D:\\tmp\\baidu_pan_profile)")
    args = parser.parse_args()

    surl = extract_surl(args.share_url)
    delay_ms = int(args.delay * 1000)

    print("=" * 50)
    print("百度网盘分享文件批量保存")
    print("=" * 50)
    print(f"  分享链接: {args.share_url}")
    print(f"  提取码:   {args.password}")
    print(f"  目标路径: {args.dest or '(自动)'}")
    print(f"  间隔:     {args.delay}s")
    print()

    with sync_playwright() as p:
        print("[1/4] 启动 Edge 浏览器...")
        context = p.chromium.launch_persistent_context(
            user_data_dir=args.profile,
            channel="msedge",
            headless=False,
            timeout=30000,
        )
        page = context.new_page()

        print("[2/4] 打开百度网盘，请登录...")
        try:
            page.goto("https://pan.baidu.com/", wait_until="domcontentloaded", timeout=60000)
        except Exception:
            pass

        logged_in = False
        for i in range(180):
            try:
                bdstoken = page.evaluate(
                    '(async()=>{try{const r=await fetch(\'/api/gettemplatevariable?fields=["bdstoken"]\');'
                    "const d=await r.json();return d.result?.bdstoken||'';}catch(e){return'';}})()"
                )
                if bdstoken:
                    logged_in = True
                    print(f"      登录成功!")
                    break
            except Exception:
                pass
            time.sleep(2)

        if not logged_in:
            print("      等待登录超时，请重试")
            context.close()
            return 1

        print("[3/4] 执行批量保存...")
        try:
            result_str = page.evaluate(
                BATCH_SAVE_JS, surl, args.password, args.dest, delay_ms
            )
        except Exception as e:
            print(f"      脚本执行失败: {e}")
            context.close()
            return 1

        result = json.loads(result_str)

        print()
        if "error" in result:
            print(f"错误: {result['error']}")
            for line in result.get("log", []):
                print(f"  {line}")
            context.close()
            return 1

        print("[4/4] 结果:")
        for line in result.get("log", []):
            print(f"  {line}")

        print()
        print("  " + "=" * 30)
        print(f"  成功: {result['success']}")
        print(f"  跳过: {result['skipped']}")
        print(f"  失败: {result['failed']}")
        if result.get("deepFixed", 0) > 0:
            print(f"  深度修复: {result['deepFixed']} 个子文件")
        print(f"  总计: {result['total']}")
        print(f"  保存位置: 我的网盘 -> {result['dest']}")
        print("  " + "=" * 30)

        time.sleep(2)
        context.close()

    print("\n完成!")
    return 0


if __name__ == "__main__":
    sys.exit(main())
