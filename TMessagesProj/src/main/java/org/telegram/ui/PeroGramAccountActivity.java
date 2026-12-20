package org.telegram.ui;

import android.content.Context;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.graphics.drawable.GradientDrawable;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;
import org.telegram.messenger.AndroidUtilities;
import org.telegram.messenger.ApplicationLoader;
import org.telegram.messenger.BuildConfig;
import org.telegram.ui.ActionBar.BaseFragment;

import java.io.IOException;
import java.util.concurrent.TimeUnit;

import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;

public class PeroGramAccountActivity extends BaseFragment {
    private static final MediaType JSON = MediaType.parse("application/json; charset=utf-8");
    private static final OkHttpClient HTTP = new OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS).readTimeout(25, TimeUnit.SECONDS).build();
    private EditText phoneInput, codeInput, usernameInput, passwordInput;
    private TextView statusView;
    private Button linkButton;

    private String baseUrl() {
        String base = BuildConfig.NIMARKO_API_BASE_URL;
        if (base == null || base.trim().isEmpty()) return null;
        return base.endsWith("/") ? base : base + "/";
    }

    private SharedPreferences prefs() {
        return ApplicationLoader.applicationContext.getSharedPreferences("perogram_account", Context.MODE_PRIVATE);
    }

    private void status(String text) {
        AndroidUtilities.runOnUIThread(() -> {
            if (statusView != null) statusView.setText(text);
        });
    }

    private void post(String path, JSONObject data, String token, java.util.function.Consumer<JSONObject> done) {
        String base = baseUrl();
        if (base == null) { status("Не настроен адрес PeroGram API."); return; }
        Request.Builder builder = new Request.Builder().url(base + path)
                .post(RequestBody.create(data.toString(), JSON)).header("Accept", "application/json");
        if (token != null && !token.isEmpty()) builder.header("Authorization", "Bearer " + token);
        HTTP.newCall(builder.build()).enqueue(new Callback() {
            @Override public void onFailure(Call call, IOException e) {
                status("Нет соединения с PeroGram API: " + e.getMessage());
            }
            @Override public void onResponse(Call call, Response response) throws IOException {
                String raw = response.body() == null ? "{}" : response.body().string();
                try {
                    JSONObject result = new JSONObject(raw);
                    if (!response.isSuccessful()) {
                        String detail = result.optString("detail", "HTTP " + response.code());
                        status("Ошибка: " + detail);
                        return;
                    }
                    done.accept(result);
                } catch (Exception e) {
                    status("Не удалось прочитать ответ API.");
                }
            }
        });
    }

    private JSONObject fields(String... pairs) throws Exception {
        JSONObject obj = new JSONObject();
        for (int i = 0; i + 1 < pairs.length; i += 2) obj.put(pairs[i], pairs[i + 1]);
        return obj;
    }

    private void sendPhoneCode() {
        String phone = phoneInput.getText().toString().trim();
        if (!phone.matches("\\+[1-9][0-9]{7,14}")) {
            status("Введи номер в международном формате, например +373...");
            return;
        }
        status("Запрашиваем код Telegram…");
        try {
            post("auth/phone/request-code", fields("phone", phone), null, result ->
                    status("Код отправлен служебным чатом Telegram. Введи его ниже."));
        } catch (Exception e) { status("Не удалось подготовить запрос."); }
    }

    private void verifyAndRegister() {
        String phone = phoneInput.getText().toString().trim();
        String code = codeInput.getText().toString().trim();
        String username = usernameInput.getText().toString().trim();
        String password = passwordInput.getText().toString();
        if (username.length() < 3 || !username.matches("[A-Za-z0-9_]+")) {
            status("Имя PeroGram: от 3 символов, латинские буквы, цифры и _.");
            return;
        }
        if (password.length() < 8) { status("Пароль должен содержать минимум 8 символов."); return; }
        status("Проверяем код Telegram…");
        try {
            post("auth/phone/verify-code", fields("phone", phone, "code", code), null, proof -> {
                String verification = proof.optString("phone_verification_token", "");
                if (verification.isEmpty()) { status("API не выдал подтверждение номера."); return; }
                status("Номер подтверждён. Создаём аккаунт PeroGram…");
                try {
                    JSONObject body = fields("username", username, "password", password,
                            "phone", phone, "phone_verification_token", verification);
                    post("auth/register", body, null, auth -> saveAuth(auth));
                } catch (Exception e) { status("Не удалось подготовить регистрацию."); }
            });
        } catch (Exception e) { status("Не удалось подготовить проверку кода."); }
    }

    private void login() {
        String username = usernameInput.getText().toString().trim();
        String password = passwordInput.getText().toString();
        if (username.isEmpty() || password.isEmpty()) { status("Введи имя и пароль PeroGram."); return; }
        status("Выполняем вход…");
        try {
            post("auth/login", fields("username", username, "password", password), null, this::saveAuth);
        } catch (Exception e) { status("Не удалось подготовить вход."); }
    }

    private void saveAuth(JSONObject result) {
        String token = result.optString("access_token", "");
        if (token.isEmpty()) { status("API не вернул токен авторизации."); return; }
        prefs().edit().putString("access_token", token)
                .apply();
        status("Аккаунт PeroGram подключён. Теперь можно привязать Telegram.");
        AndroidUtilities.runOnUIThread(() -> { if (linkButton != null) linkButton.setEnabled(true); });
    }

    private void createLinkCode() {
        String token = prefs().getString("access_token", "");
        if (token.isEmpty()) { status("Сначала войди или зарегистрируй аккаунт PeroGram."); return; }
        status("Создаём одноразовый код привязки…");
        try {
            post("auth/telegram/link-code", new JSONObject(), token, result -> {
                String code = result.optString("code", "");
                String bot = result.optString("bot_username", "peronumber");
                int ttl = result.optInt("expires_in", 300);
                status("Код: " + code + "\nОткрой @" + bot + " и отправь ему этот код. Срок действия: " + ttl + " сек.");
            });
        } catch (Exception e) { status("Не удалось создать код привязки."); }
    }

    @Override
    public View createView(Context context) {
        ScrollView scroll = new ScrollView(context);
        LinearLayout layout = new LinearLayout(context);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(AndroidUtilities.dp(18), AndroidUtilities.dp(20), AndroidUtilities.dp(18), AndroidUtilities.dp(28));
        layout.setBackgroundColor(Color.rgb(244, 247, 250));
        scroll.addView(layout, new ScrollView.LayoutParams(-1, -2));

        TextView title = new TextView(context);
        title.setText("Аккаунт PeroGram");
        title.setTextSize(24);
        title.setTypeface(null, android.graphics.Typeface.BOLD);
        title.setTextColor(Color.rgb(32, 54, 74));
        layout.addView(title, new LinearLayout.LayoutParams(-1, -2));

        TextView info = new TextView(context);
        info.setText("Создай отдельный аккаунт PeroGram или войди в существующий. Для регистрации код подтверждения придёт от Telegram. Пароль Telegram здесь не вводи.");
        info.setTextSize(14);
        info.setTextColor(Color.rgb(102, 119, 136));
        info.setPadding(0, AndroidUtilities.dp(8), 0, AndroidUtilities.dp(12));
        layout.addView(info, new LinearLayout.LayoutParams(-1, -2));

        phoneInput = field(context, layout, "Номер телефона (+373…)");
        codeInput = field(context, layout, "Код из Telegram");
        usernameInput = field(context, layout, "Имя пользователя PeroGram");
        passwordInput = field(context, layout, "Пароль PeroGram");
        passwordInput.setInputType(129);

        addButton(context, layout, "Получить код Telegram", v -> sendPhoneCode());
        addButton(context, layout, "Подтвердить номер и зарегистрироваться", v -> verifyAndRegister());
        addButton(context, layout, "Войти в существующий аккаунт", v -> login());
        linkButton = addButton(context, layout, "Привязать Telegram к PeroGram", v -> createLinkCode());

        statusView = new TextView(context);
        statusView.setTextSize(14);
        statusView.setTextColor(Color.rgb(44, 65, 83));
        statusView.setPadding(0, AndroidUtilities.dp(16), 0, 0);
        layout.addView(statusView, new LinearLayout.LayoutParams(-1, -2));
        boolean signedIn = !prefs().getString("access_token", "").isEmpty();
        linkButton.setEnabled(signedIn);
        statusView.setText(signedIn ? "Сохранён вход в PeroGram. Можно создать код привязки." : "Сначала зарегистрируйся или войди.");
        fragmentView = scroll;
        return scroll;
    }

    private EditText field(Context context, LinearLayout parent, String hint) {
        EditText edit = new EditText(context);
        edit.setSingleLine(true);
        edit.setTextSize(16);
        edit.setTextColor(Color.rgb(35, 55, 75));
        edit.setHintTextColor(Color.rgb(139, 154, 168));
        edit.setHint(hint);
        GradientDrawable fieldBg = new GradientDrawable();
        fieldBg.setColor(Color.WHITE);
        fieldBg.setCornerRadius(AndroidUtilities.dp(12));
        fieldBg.setStroke(AndroidUtilities.dp(1), Color.rgb(222, 231, 238));
        edit.setBackground(fieldBg);
        edit.setPadding(AndroidUtilities.dp(14), 0, AndroidUtilities.dp(14), 0);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, AndroidUtilities.dp(52));
        lp.bottomMargin = AndroidUtilities.dp(6);
        parent.addView(edit, lp);
        return edit;
    }

    private Button addButton(Context context, LinearLayout parent, String label, View.OnClickListener click) {
        Button button = new Button(context);
        button.setText(label);
        button.setTextColor(Color.WHITE);
        button.setTextSize(14);
        button.setAllCaps(false);
        button.setTypeface(null, android.graphics.Typeface.BOLD);
        GradientDrawable buttonBg = new GradientDrawable();
        buttonBg.setColor(Color.rgb(36, 129, 204));
        buttonBg.setCornerRadius(AndroidUtilities.dp(12));
        button.setBackground(buttonBg);
        button.setPadding(AndroidUtilities.dp(12), AndroidUtilities.dp(5), AndroidUtilities.dp(12), AndroidUtilities.dp(5));
        button.setOnClickListener(click);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = AndroidUtilities.dp(4);
        parent.addView(button, lp);
        return button;
    }
}
