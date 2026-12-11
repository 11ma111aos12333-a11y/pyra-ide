package com.pyra.ide;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Bundle;
import android.view.Gravity;
import android.view.ViewGroup;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

/**
 * شاشة الاتصال بالخادم — تُفتح من رابط pyra-connect أو عند انقطاع الاتصال.
 */
public class ConnectActivity extends Activity {

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        int pad = (int) (getResources().getDisplayMetrics().density * 20);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(pad, pad * 2, pad, pad);
        root.setBackgroundColor(0xFF070b16);
        root.setGravity(Gravity.CENTER_HORIZONTAL);

        TextView title = new TextView(this);
        title.setText("Pyra IDE ⚡");
        title.setTextSize(26);
        title.setTextColor(0xFFEAf1FF);
        title.setGravity(Gravity.CENTER);
        root.addView(title);

        TextView help = new TextView(this);
        help.setText(getString(R.string.help_text));
        help.setTextSize(14);
        help.setTextColor(0xFF8FA3C8);
        help.setPadding(0, pad / 2, 0, pad / 2);
        root.addView(help);

        EditText url = new EditText(this);
        url.setText(getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                .getString(MainActivity.KEY_URL, MainActivity.DEFAULT_URL));
        url.setHint("http://127.0.0.1:8000");
        url.setTextColor(0xFFEAf1FF);
        url.setHintTextColor(0xFF5D719A);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT);
        lp.topMargin = pad / 2;
        root.addView(url, lp);

        Button go = new Button(this);
        go.setText(getString(R.string.connect_button));
        go.setBackgroundColor(0xFF2DD4A7);
        go.setTextColor(0xFF03251C);
        root.addView(go, lp);

        go.setOnClickListener(v -> {
            String u = url.getText().toString().trim();
            if (!u.startsWith("http://") && !u.startsWith("https://")) u = "http://" + u;
            getSharedPreferences(MainActivity.PREFS, MODE_PRIVATE)
                    .edit().putString(MainActivity.KEY_URL, u).apply();
            Intent i = new Intent(this, MainActivity.class);
            i.setData(Uri.parse(u));
            startActivity(i);
            finish();
        });

        // إن وصل الرابط من المتصفح، املأ الحقل ثم اتصل مباشرة
        if (getIntent() != null && getIntent().getData() != null) {
            String q = getIntent().getData().getQueryParameter("url");
            if (q != null) url.setText(q);
        }

        setContentView(root);
    }
}
