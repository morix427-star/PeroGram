package org.telegram.ui;

import android.app.Activity;
import android.os.Bundle;
import android.graphics.Typeface;
import android.text.InputType;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONArray;
import org.json.JSONObject;
import org.telegram.messenger.BuildConfig;
import org.telegram.messenger.UserConfig;

import java.io.IOException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import okhttp3.MediaType;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.RequestBody;
import okhttp3.Response;

public class PeroGramAdminActivity extends Activity {
    private static final MediaType JSON = MediaType.parse("application/json; charset=utf-8");
    private static final OkHttpClient HTTP = new OkHttpClient();
    private static final ExecutorService IO = Executors.newSingleThreadExecutor();

    private String adminToken;
    private volatile boolean adminReady;
    private LinearLayout root;
    private LinearLayout content;
    private TextView status;
    private EditText codeInput;
    private EditText passwordInput;
    private EditText userIdInput;
    private EditText starsInput;
    private EditText gramInput;
    private EditText giftNameInput;
    private EditText giftKeyInput;
    private EditText giftPriceInput;
    private EditText giftStockInput;
    private EditText walletCreditInput;
    private EditText anonymousNumberInput;
    private TextView walletBalanceView;
    private LinearLayout giftsList;
    private int usersStartIndex = -1;

    private String apiUrl(String path) {
        String base = BuildConfig.NIMARKO_API_BASE_URL == null ? "" : BuildConfig.NIMARKO_API_BASE_URL.trim();
        while (base.endsWith("/")) base = base.substring(0, base.length() - 1);
        return base + path;
    }

    @Override
    protected void onCreate(Bundle state) {
        super.onCreate(state);
        openAdminForCurrentAccount();
    }

    private void buildPage(String title) {
        root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(dp(18), dp(12), dp(18), dp(18));
        root.setBackgroundColor(0xFFF4F5F7);

        TextView heading = new TextView(this);
        heading.setText(title);
        heading.setTextSize(24);
        heading.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        heading.setTextColor(0xFF17191C);
        root.addView(heading, new LinearLayout.LayoutParams(-1, -2));

        status = new TextView(this);
        status.setTextColor(0xFF555B65);
        status.setTextSize(14);
        status.setPadding(0, dp(8), 0, dp(8));
        root.addView(status, new LinearLayout.LayoutParams(-1, -2));

        ScrollView scroll = new ScrollView(this);
        content = new LinearLayout(this);
        content.setOrientation(LinearLayout.VERTICAL);
        scroll.addView(content);
        root.addView(scroll, new LinearLayout.LayoutParams(-1, 0, 1));
        setContentView(root);
    }

    private void openAdminForCurrentAccount() {
        buildPage("Панель администратора PeroGram");
        status.setText("Проверяю права администратора…");
        long telegramUserId = UserConfig.getInstance(UserConfig.selectedAccount).getClientUserId();
        if (telegramUserId <= 0) {
            status.setText("Не удалось определить Telegram-аккаунт. Перезапусти приложение и попробуй снова.");
            return;
        }
        if (BuildConfig.NIMARKO_API_BASE_URL == null || BuildConfig.NIMARKO_API_BASE_URL.trim().isEmpty()) {
            status.setText("Не настроен адрес PeroGram API. Укажи NIMARKO_API_BASE_URL в конфигурации сборки.");
            return;
        }
        JSONObject body = new JSONObject();
        try { body.put("telegram_user_id", telegramUserId); } catch (Exception ignored) {}
        IO.execute(() -> {
            try {
                JSONObject result = request("POST", "/admin/auth/device", body, false);
                String token = result.optString("access_token", "");
                if (token.isEmpty()) throw new IOException("Сервер не выдал токен администратора.");
                adminToken = token;
                adminReady = true;
                runOnUiThread(() -> {
                    showDashboard();
                    status.setText("Права администратора подтверждены.");
                    loadWallet();
                    loadGifts();
                    loadUsers();
                });
            } catch (Exception e) {
                adminReady = false;
                adminToken = null;
                runOnUiThread(() -> {
                    buildPage("Доступ к PeroGram Admin");
                    String message = e.getMessage() == null ? "Не удалось проверить права администратора." : e.getMessage();
                    status.setText("Доступ запрещён или сервер недоступен. " + message);
                    Toast.makeText(this, message, Toast.LENGTH_LONG).show();
                });
            }
        });
    }

    private void handleLoginResult(JSONObject result) {
        if (result.optBoolean("password_required")) {
            status.setText("Telegram запросил пароль двухэтапной проверки.");
            return;
        }
        String token = result.optString("access_token", "");
        if (token.isEmpty()) {
            status.setText("Сервер не вернул токен администратора.");
            return;
        }
        adminToken = token;
        showDashboard();
    }

    private void showDashboard() {
        buildPage("Панель администратора PeroGram");
        addText("Управление только внутренними аккаунтами PeroGram, их Premium, звёздами и Gram.");
        userIdInput = addInput("@username пользователя PeroGram", InputType.TYPE_CLASS_TEXT);
        starsInput = addInput("Количество звёзд для начисления", InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_SIGNED);
        gramInput = addInput("Количество Gram для начисления", InputType.TYPE_CLASS_NUMBER | InputType.TYPE_NUMBER_FLAG_SIGNED);

        addSection("Анонимные номера +888");
        addText("Назначай уникальный отображаемый номер пользователю PeroGram. Это виртуальный номер внутри форка, он не меняет номер Telegram.");
        anonymousNumberInput = addInput("Номер +88812345678", InputType.TYPE_CLASS_PHONE);
        addButton("Выдать / изменить номер выбранному", this::assignAnonymousNumber);
        addButton("Снять анонимный номер у выбранного", () -> assignAnonymousNumber(true));

        addSection("Верификация аккаунта");
        addText("Синяя галочка доступна только аккаунту владельца с подтверждённым номером администратора Telegram.");
        addButton("Выдать галочку моему аккаунту", () -> setOwnerVerification(true));
        addButton("Снять галочку с моего аккаунта", () -> setOwnerVerification(false));

        addSection("Premium PeroGram");
        addButton("Выдать Premium всем", () -> bulkAction("premium", true));
        addButton("Выдать Premium выбранному", () -> updateOne("premium", true));
        addButton("Снять Premium у выбранного", () -> updateOne("premium", false));

        addSection("Кошелёк администратора PeroGram");
        walletBalanceView = new TextView(this);
        walletBalanceView.setText("Баланс: загружается…");
        walletBalanceView.setTextSize(17);
        walletBalanceView.setTextColor(0xFF20242A);
        content.addView(walletBalanceView, new LinearLayout.LayoutParams(-1, -2));
        walletCreditInput = addInput("Сколько Stars добавить в мой кошелёк", InputType.TYPE_CLASS_NUMBER);
        addButton("Начислить Stars в мой кошелёк", this::creditWallet);
        addButton("Обновить баланс кошелька", this::loadWallet);

        addSection("Звёзды PeroGram");
        addButton("Начислить звёзды выбранному", () -> updateOne("stars_delta", parseAmount(starsInput)));
        addButton("Начислить звёзды всем", () -> bulkAction("stars_delta", parseAmount(starsInput)));

        addSection("Gram PeroGram");
        addButton("Начислить Gram выбранному", () -> updateOne("gram_delta", parseAmount(gramInput)));
        addButton("Начислить Gram всем", () -> bulkAction("gram_delta", parseAmount(gramInput)));

        addSection("Подарки PeroGram");
        addText("Добавляй обычные подарки в каталог форка. Без фонов, моделей, цветов и крафта. Plush Pepe также доступен.");
        giftNameInput = addInput("Название подарка (например, Plush Pepe)", InputType.TYPE_CLASS_TEXT);
        giftKeyInput = addInput("Ключ подарка (например, plush_pepe)", InputType.TYPE_CLASS_TEXT);
        giftPriceInput = addInput("Цена в звёздах", InputType.TYPE_CLASS_NUMBER);
        giftStockInput = addInput("Количество на складе", InputType.TYPE_CLASS_NUMBER);
        addButton("Добавить подарок в каталог", this::createGift);
        addButton("Отправить подарок этому пользователю (спишется с моего кошелька)", this::sendGift);
        addButton("Обновить список подарков", this::loadGifts);
        giftsList = new LinearLayout(this);
        giftsList.setOrientation(LinearLayout.VERTICAL);
        content.addView(giftsList, new LinearLayout.LayoutParams(-1, -2));
        addSection("Пользователи PeroGram");
        addButton("Обновить список", this::loadUsers);
        usersStartIndex = content.getChildCount();
    }


    private void setOwnerVerification(boolean verified) {
        String username = userIdInput == null ? "" : userIdInput.getText().toString().trim().replace("@", "");
        if (username.isEmpty()) {
            status.setText("Укажи свой @username PeroGram в поле пользователя.");
            return;
        }
        JSONObject body = new JSONObject();
        try { body.put("verified", verified); } catch (Exception ignored) {}
        runRequest("/admin/users/by-username/" + username + "/verification", body, result -> {
            boolean enabled = result.optBoolean("verified");
            getSharedPreferences("perogram", MODE_PRIVATE).edit().putBoolean("owner_verified", enabled).apply();
            status.setText(enabled
                    ? "Синяя галочка выдана аккаунту @" + result.optString("username") + ". Перезапусти экран профиля."
                    : "Галочка снята с аккаунта @" + result.optString("username") + ".");
            loadUsers();
        }, "PUT");
    }

    private void assignAnonymousNumber() { assignAnonymousNumber(false); }

    private void assignAnonymousNumber(boolean clear) {
        String username = userIdInput == null ? "" : userIdInput.getText().toString().trim().replace("@", "");
        String number = clear ? "" : (anonymousNumberInput == null ? "" : anonymousNumberInput.getText().toString().trim());
        if (username.isEmpty()) { status.setText("Сначала выбери пользователя PeroGram или укажи @username."); return; }
        if (!number.isEmpty() && !number.matches("\\+888[0-9]{8}")) {
            status.setText("Формат: +888 и ещё 8 цифр, например +88812345678.");
            return;
        }
        JSONObject body = new JSONObject();
        try { body.put("number", number.isEmpty() ? JSONObject.NULL : number); } catch (Exception ignored) {}
        runRequest("/admin/users/by-username/" + username + "/anonymous-number", body, result -> {
            String assigned = result.optString("anonymous_number", "");
            if (assigned.isEmpty()) assigned = "номер снят";
            status.setText("Для @" + result.optString("username") + ": " + assigned);
            if (anonymousNumberInput != null) anonymousNumberInput.setText("");
            loadUsers();
        }, "PUT");
    }

    private void creditWallet() {
        int amount = parseAmount(walletCreditInput);
        if (amount <= 0) { status.setText("Укажи положительное количество Stars."); return; }
        JSONObject body = new JSONObject();
        try { body.put("amount", amount); } catch (Exception ignored) {}
        runRequest("/admin/wallet/credit", body, result -> {
            walletCreditInput.setText("");
            status.setText("В кошелёк PeroGram добавлено " + amount + " Stars.");
            showWalletBalance(result.optInt("stars_balance"));
        });
    }

    private void loadWallet() {
        if (!adminReady) return;
        IO.execute(() -> {
            try {
                JSONObject result = request("GET", "/admin/wallet", null, true);
                runOnUiThread(() -> showWalletBalance(result.optInt("stars_balance")));
            } catch (Exception e) { showError(e); }
        });
    }

    private void showWalletBalance(int balance) {
        if (walletBalanceView != null) walletBalanceView.setText("⭐ Мой баланс PeroGram: " + balance + " Stars");
    }

    private void createGift() {
        String name = giftNameInput.getText().toString().trim();
        String key = giftKeyInput.getText().toString().trim().toLowerCase();
        int price = parseAmount(giftPriceInput);
        int stock = parseAmount(giftStockInput);
        if (name.length() < 2 || key.length() < 2 || price <= 0 || stock < 0) {
            status.setText("Укажи название, ключ, цену больше нуля и количество (0 или больше).");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("name", name);
            body.put("gift_key", key);
            body.put("price_stars", price);
            body.put("stock", stock);
        } catch (Exception ignored) {}
        runRequest("/admin/gifts", body, result -> {
            status.setText("Подарок «" + result.optString("name") + "» добавлен в каталог.");
            giftNameInput.setText(""); giftKeyInput.setText("");
            giftPriceInput.setText(""); giftStockInput.setText("");
            loadGifts();
        });
    }

    private void sendGift() {
        String username = userIdInput.getText().toString().trim();
        String giftKey = giftKeyInput.getText().toString().trim();
        if (username.isEmpty() || giftKey.isEmpty()) {
            status.setText("Укажи @username получателя и ключ подарка.");
            return;
        }
        JSONObject body = new JSONObject();
        try {
            body.put("username", username);
            body.put("gift_key", giftKey);
        } catch (Exception ignored) {}
        runRequest("/admin/gifts/send", body, result -> {
            status.setText("Подарок «" + result.optJSONObject("gift").optString("name")
                    + "» отправлен @" + result.optString("recipient") + ". Остаток кошелька: " + result.optInt("wallet_stars_balance") + " Stars.");
            showWalletBalance(result.optInt("wallet_stars_balance"));
            loadGifts();
        });
    }

    private void loadGifts() {
        if (!adminReady) { status.setText("Подключение прав администратора…"); return; }
        status.setText("Загружаю каталог подарков…");
        IO.execute(() -> {
            try {
                JSONObject result = request("GET", "/admin/gifts", null, true);
                JSONArray gifts = result.optJSONArray("gifts");
                runOnUiThread(() -> {
                    giftsList.removeAllViews();
                    if (gifts == null) { status.setText("Не удалось получить каталог подарков."); return; }
                    for (int i = 0; i < gifts.length(); i++) {
                        JSONObject gift = gifts.optJSONObject(i);
                        if (gift == null) continue;
                        TextView row = new TextView(this);
                        row.setText("🎁 " + gift.optString("name") + "  •  ⭐ " + gift.optInt("price_stars")
                                + "  •  Остаток: " + gift.optInt("stock")
                                + "\nКлюч: " + gift.optString("gift_key") + "  •  " + (gift.optBoolean("active") ? "Активен" : "Скрыт"));
                        row.setTextSize(14); row.setTextColor(0xFF20242A);
                        row.setPadding(dp(12), dp(12), dp(12), dp(12)); row.setBackgroundColor(0xFFFFFFFF);
                        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2); lp.bottomMargin = dp(6);
                        giftsList.addView(row, lp);
                    }
                    status.setText("Подарков в каталоге: " + gifts.length());
                });
            } catch (Exception e) { showError(e); }
        });
    }

    // Build fix: keep user-list text formatting valid Java.
    private void loadUsers() {
        if (!adminReady) { status.setText("Подключение прав администратора…"); return; }
        status.setText("Загружаю пользователей PeroGram…");
        IO.execute(() -> {
            try {
                JSONObject result = request("GET", "/admin/users?limit=500", null, true);
                JSONArray users = result.optJSONArray("users");
                runOnUiThread(() -> {
                    if (usersStartIndex >= 0 && content.getChildCount() > usersStartIndex) {
                        content.removeViews(usersStartIndex, content.getChildCount() - usersStartIndex);
                    }
                    if (users == null) {
                        status.setText("Сервер не вернул список пользователей.");
                        return;
                    }
                    status.setText("Пользователей PeroGram: " + users.length());
                    for (int i = 0; i < users.length(); i++) {
                        JSONObject u = users.optJSONObject(i);
                        if (u == null) continue;
                        final String id = String.valueOf(u.optInt("id"));
                        String line = "#" + id + "  @" + u.optString("username")
                                + "\nНомер PeroGram: " + (u.optString("anonymous_number", "").isEmpty() ? "не назначен" : u.optString("anonymous_number"))
                                + "\nВерификация: " + (u.optBoolean("verified") ? "✓ подтверждён" : "нет")
                                + "\nPremium: " + (u.optBoolean("premium") ? "да" : "нет")
                                + "   •   ⭐ " + u.optInt("stars_balance")
                                + "   •   Gram " + u.optInt("gram_balance");
                        TextView row = new TextView(this);
                        row.setText(line);
                        row.setTextSize(14);
                        row.setTextColor(0xFF20242A);
                        row.setPadding(dp(12), dp(12), dp(12), dp(12));
                        row.setBackgroundColor(0xFFFFFFFF);
                        row.setOnClickListener(v -> userIdInput.setText("@" + u.optString("username")));
                        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
                        lp.bottomMargin = dp(6);
                        content.addView(row, lp);
                    }
                });
            } catch (Exception e) {
                showError(e);
            }
        });
    }

    private void updateOne(String key, Object value) {
        String id = userIdInput.getText().toString().trim();
        if (id.isEmpty()) { status.setText("Укажи @username или выбери пользователя из списка."); return; }
        if (value instanceof Integer && (Integer) value <= 0) { status.setText("Введите положительное количество."); return; }
        JSONObject body = new JSONObject();
        try { body.put(key, value); } catch (Exception ignored) {}
        runRequest("/admin/users/by-username/" + id.replace("@", ""), body, result -> {
            status.setText("Изменения сохранены для @" + result.optString("username") + ".");
            loadUsers();
        }, "PATCH");
    }

    private void bulkAction(String key, Object value) {
        if (value instanceof Integer && (Integer) value <= 0) { status.setText("Введите положительное количество."); return; }
        JSONObject body = new JSONObject();
        try { body.put(key, value); } catch (Exception ignored) {}
        runRequest("/admin/users/bulk", body, result -> {
            status.setText("Готово. Обновлено пользователей: " + result.optInt("updated") + ".");
            loadUsers();
        });
    }

    private int parseAmount(EditText field) {
        try { return Integer.parseInt(field.getText().toString().trim()); }
        catch (Exception e) { return 0; }
    }

    private void runRequest(String path, JSONObject body, Success success) {
        runRequest(path, body, success, "POST");
    }

    private void runRequest(String path, JSONObject body, Success success, String method) {
        if (!adminReady) { status.setText("Подключение прав администратора…"); return; }
        status.setText("Выполняю запрос…");
        IO.execute(() -> {
            try {
                JSONObject result = request(method, path, body, adminToken != null);
                runOnUiThread(() -> success.done(result));
            } catch (Exception e) {
                showError(e);
            }
        });
    }

    private JSONObject request(String method, String path, JSONObject body, boolean authenticated) throws Exception {
        Request.Builder builder = new Request.Builder().url(apiUrl(path));
        if (authenticated && adminToken != null) builder.header("Authorization", "Bearer " + adminToken);
        if ("GET".equals(method)) builder.get();
        else {
            RequestBody requestBody = RequestBody.create(body == null ? "{}" : body.toString(), JSON);
            if ("PATCH".equals(method)) builder.patch(requestBody);
            else if ("PUT".equals(method)) builder.put(requestBody);
            else builder.post(requestBody);
        }
        try (Response response = HTTP.newCall(builder.build()).execute()) {
            String text = response.body() == null ? "{}" : response.body().string();
            JSONObject json = new JSONObject(text);
            if (!response.isSuccessful()) throw new IOException(json.optString("detail", "HTTP " + response.code()));
            return json;
        }
    }

    private void showError(Exception e) {
        runOnUiThread(() -> {
            String message = e.getMessage() == null ? "Ошибка запроса" : e.getMessage();
            status.setText(message);
            Toast.makeText(this, message, Toast.LENGTH_LONG).show();
        });
    }

    private void addText(String value) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(14);
        view.setTextColor(0xFF555B65);
        view.setPadding(0, dp(8), 0, dp(10));
        content.addView(view, new LinearLayout.LayoutParams(-1, -2));
    }

    private void addSection(String value) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(17);
        view.setTypeface(Typeface.DEFAULT, Typeface.BOLD);
        view.setTextColor(0xFF20242A);
        view.setPadding(0, dp(14), 0, dp(8));
        content.addView(view, new LinearLayout.LayoutParams(-1, -2));
    }

    private EditText addInput(String hint, int inputType) {
        EditText field = new EditText(this);
        field.setSingleLine(true);
        field.setHint(hint);
        field.setInputType(inputType);
        field.setTextSize(15);
        field.setPadding(dp(12), 0, dp(12), 0);
        field.setBackgroundColor(0xFFFFFFFF);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, dp(50));
        lp.bottomMargin = dp(8);
        content.addView(field, lp);
        return field;
    }

    private void addButton(String label, Runnable action) {
        Button button = new Button(this);
        button.setText(label);
        button.setAllCaps(false);
        button.setOnClickListener(v -> action.run());
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, -2);
        lp.bottomMargin = dp(6);
        content.addView(button, lp);
    }

    private int dp(float value) {
        return (int) (value * getResources().getDisplayMetrics().density + 0.5f);
    }

    private interface Success { void done(JSONObject result); }
}
