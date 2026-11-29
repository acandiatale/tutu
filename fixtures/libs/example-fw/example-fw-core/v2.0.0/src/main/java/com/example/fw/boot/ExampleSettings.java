package com.example.fw.boot;

import java.util.List;

import org.springframework.boot.context.properties.bind.Bindable;
import org.springframework.boot.context.properties.bind.Binder;
import org.springframework.core.env.Environment;

/** Reads the framework's {@code example.*} keys. */
final class ExampleSettings {

    static final String PREFIX = "example";

    private ExampleSettings() {
    }

    static String text(Environment env, String key, String fallback) {
        String v = env.getProperty(PREFIX + "." + key);
        return v == null || v.trim().isEmpty() ? fallback : v.trim();
    }

    static boolean flag(Environment env, String key, boolean fallback) {
        return Boolean.parseBoolean(text(env, key, Boolean.toString(fallback)));
    }

    /** A list key: {@code a,b} or {@code key[0]=a}, {@code key[1]=b}. */
    static List<String> list(Environment env, String key) {
        return Binder.get(env).bind(PREFIX + "." + key, Bindable.listOf(String.class)).orElse(List.of());
    }
}
