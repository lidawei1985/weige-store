package com.weige.appstore;

import android.os.Handler;
import android.os.Looper;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;

public class Downloader {
    public interface Cb {
        void progress(int pct, long got, long total);

        void done(File f);

        void fail(String err);
    }

    private static final Handler UI = new Handler(Looper.getMainLooper());
    private static volatile boolean cancelled = false;

    public static void cancel() {
        cancelled = true;
    }

    /** 当贝 CDN（TencentEdgeOne）对非浏览器 UA 直接回 567，必须伪装成浏览器并且带 Referer，
     *  否则 260 个第三方应用「一点下载就失败」。自建镜像/其他源带上也无副作用。 */
    private static final String UA =
            "Mozilla/5.0 (Linux; Android 9; TV) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36";

    private static boolean needReferer(String url) {
        return url != null && (url.contains("qingyingyong.net") || url.contains("dangbei"));
    }

    /** 真 APK 一定是 zip，头 4 字节是 PK\x03\x04。 */
    private static boolean isApk(File f) {
        java.io.FileInputStream in = null;
        try {
            in = new java.io.FileInputStream(f);
            byte[] h = new byte[4];
            if (in.read(h) != 4) return false;
            return h[0] == 'P' && h[1] == 'K' && h[2] == 3 && h[3] == 4;
        } catch (Exception e) {
            return false;
        } finally {
            try {
                if (in != null) in.close();
            } catch (Exception ignore) {
            }
        }
    }

    public static void download(final android.content.Context ctx, final String url,
                               final String filename, final Cb cb) {
        cancelled = false;
        new Thread(new Runnable() {
            public void run() {
                HttpURLConnection c = null;
                try {
                    File dir = new File(ctx.getCacheDir(), "apk");
                    if (!dir.exists() && !dir.mkdirs()) {
                        throw new Exception("无法创建下载目录");
                    }
                    final File out = new File(dir, filename);
                    if (out.exists() && out.length() > 50000 && isApk(out)) {
                        UI.post(new Runnable() {
                            public void run() {
                                cb.progress(100, out.length(), out.length());
                                cb.done(out);
                            }
                        });
                        return;
                    }
                    if (out.exists()) out.delete();   // 上次下坏的（HTML 错误页）直接清掉重下
                    c = (HttpURLConnection) new URL(url).openConnection();
                    c.setConnectTimeout(8000);
                    c.setReadTimeout(40000);
                    c.setRequestProperty("User-Agent", UA);
                    if (needReferer(url)) {
                        c.setRequestProperty("Referer", "https://www.dangbei.com/");
                        c.setRequestProperty("Accept", "*/*");
                    }
                    c.connect();
                    long total = c.getContentLength();
                    InputStream in = c.getInputStream();
                    File tmp = new File(dir, filename + ".part");
                    FileOutputStream fo = new FileOutputStream(tmp);
                    byte[] buf = new byte[65536];
                    int n;
                    long got = 0;
                    int last = -1;
                    while ((n = in.read(buf)) > 0) {
                        if (cancelled) {
                            fo.close();
                            tmp.delete();
                            return;
                        }
                        fo.write(buf, 0, n);
                        got += n;
                        final int pct = total > 0 ? (int) (got * 100 / total) : 0;
                        if (pct != last) {
                            last = pct;
                            final long g = got, t = total;
                            UI.post(new Runnable() {
                                public void run() {
                                    cb.progress(pct, g, t);
                                }
                            });
                        }
                    }
                    fo.close();
                    in.close();
                    c.disconnect();
                    if (total > 0 && got != total) {
                        tmp.delete();
                        throw new Exception("下载不完整 " + got + "/" + total);
                    }
                    if (out.exists()) out.delete();
                    if (!tmp.renameTo(out)) {
                        throw new Exception("写入失败");
                    }
                    // 服务器有时回 200 + 一段 HTML 错误页（CDN 防盗链），必须验真身，
                    // 否则会「下载完成」然后调起安装器报解析失败，用户以为文件坏了。
                    if (!isApk(out)) {
                        out.delete();
                        throw new Exception("下载到的不是安装包（源站拒绝）");
                    }
                    UI.post(new Runnable() {
                        public void run() {
                            cb.done(out);
                        }
                    });
                } catch (final Exception e) {
                    android.util.Log.e("WeigeStore", "download fail: " + url + " => " + e);
                    UI.post(new Runnable() {
                        public void run() {
                            cb.fail(String.valueOf(e.getMessage()));
                        }
                    });
                } finally {
                    if (c != null) c.disconnect();
                }
            }
        }).start();
    }
}
