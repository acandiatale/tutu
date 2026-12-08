package com.example.desk.support;

/** Plain class, carried by the conversion. Bean greetingFormatter, which the bean maskingService refers to. */
public class GreetingFormatter {
    private String prefix = "[";
    private String suffix = "]";

    public void setPrefix(String prefix) {
        this.prefix = prefix;
    }

    public void setSuffix(String suffix) {
        this.suffix = suffix;
    }

    public String wrap(String text) {
        return prefix + text + suffix;
    }

    public String empty() {
        return prefix + suffix;
    }
}
