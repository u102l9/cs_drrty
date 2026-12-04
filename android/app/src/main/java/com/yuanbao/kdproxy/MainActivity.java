package com.yuanbao.kdproxy;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.graphics.Color;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.InputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.NetworkInterface;
import java.util.Enumeration;

/**
 * 在安卓手机上直接跑 Python 反代服务（Chaquopy 内嵌 CPython）。
 * 打开 App 即监听 0.0.0.0:8787，本机/局域网都能访问。
 */
public class MainActivity extends Activity {

    private static final int PORT = 8787;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        String cfgJson;
        String apiKey = "";
        try {
            JSONObject jo = new JSONObject(readAsset("config.json"));
            apiKey = jo.optString("api_key", "");
            // 登录刷新后的 KDUSS 要写到应用私有目录，_MEIPASS / cwd 通常只读
            jo.put("_runtime_path",
                    new File(getExternalFilesDir(null), "runtime.json").getAbsolutePath());
            cfgJson = jo.toString();
        } catch (Exception e) {
            cfgJson = "";
            apiKey = "";
        }

        final String ip = lanIp();
        final String key = apiKey;
        final String config = cfgJson;

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(36, 56, 36, 36);
        root.setBackgroundColor(Color.parseColor("#F5F6FA"));

        TextView title = new TextView(this);
        title.setText("⚡ 快对 AI 反代");
        title.setTextSize(22);
        title.setTextColor(Color.parseColor("#1F2330"));
        title.setGravity(Gravity.CENTER_HORIZONTAL);
        root.addView(title);

        TextView info = new TextView(this);
        info.setTextSize(14);
        info.setTextColor(Color.parseColor("#43495A"));
        info.setPadding(0, 28, 0, 0);
        info.setText(
                "服务状态：启动中…\n\n"
              + "本机地址：http://127.0.0.1:" + PORT + "\n"
              + "局域网　：http://" + ip + ":" + PORT + "\n\n"
              + "API Key：" + (key.isEmpty() ? "(未开启鉴权)" : key) + "\n\n"
              + "OpenAI 兼容端点：\n"
              + "  POST /v1/chat/completions\n"
              + "  Authorization: Bearer <key>\n\n"
              + "做题台：浏览器打开上面的地址\n"
              + "（局域网设备需与手机在同一 WiFi）"
        );
        root.addView(info);

        Button copy = new Button(this);
        copy.setText("复制局域网地址");
        copy.setAllCaps(false);
        copy.setOnClickListener(new View.OnClickListener() {
            @Override public void onClick(View v) {
                ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
                cm.setPrimaryClip(ClipData.newPlainText("url", "http://" + ip + ":" + PORT));
                Toast.makeText(MainActivity.this, "已复制", Toast.LENGTH_SHORT).show();
            }
        });
        root.addView(copy);

        TextView log = new TextView(this);
        log.setTextSize(11);
        log.setTextColor(Color.parseColor("#8A90A0"));
        log.setPadding(0, 24, 0, 0);
        log.setText("提示：保持 App 在后台运行；登录态过期可在 /v1/login 用账号密码刷新。");
        root.addView(log);

        ScrollView sv = new ScrollView(this);
        sv.addView(root);
        setContentView(sv);

        // Chaquopy 起 Python 服务（后台线程，纯标准库）
        new Thread(new Runnable() {
            @Override public void run() {
                try {
                    if (!Python.isStarted()) {
                        Python.start(new AndroidPlatform(getApplicationContext()));
                    }
                    Python.getInstance().getModule("main").callAttr("start", config);
                } catch (Exception e) {
                    android.util.Log.e("KdProxy", "start failed", e);
                }
            }
        }, "kdproxy-server").start();
    }

    private String readAsset(String name) throws Exception {
        InputStream is = getAssets().open(name);
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        byte[] buf = new byte[4096];
        int n;
        while ((n = is.read(buf)) > 0) {
            out.write(buf, 0, n);
        }
        is.close();
        return out.toString("UTF-8");
    }

    private String lanIp() {
        try {
            for (Enumeration<NetworkInterface> en = NetworkInterface.getNetworkInterfaces();
                 en.hasMoreElements(); ) {
                NetworkInterface ni = en.nextElement();
                for (Enumeration<InetAddress> ea = ni.getInetAddresses();
                     ea.hasMoreElements(); ) {
                    InetAddress a = ea.nextElement();
                    if (!a.isLoopbackAddress() && a instanceof Inet4Address) {
                        return a.getHostAddress();
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return "127.0.0.1";
    }
}
