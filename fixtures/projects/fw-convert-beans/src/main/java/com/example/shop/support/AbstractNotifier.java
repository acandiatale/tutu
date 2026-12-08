package com.example.shop.support;

/** C9: base class another own class extends. */
public abstract class AbstractNotifier {
    private String sender;

    public void setSender(String sender) {
        this.sender = sender;
    }

    public String getSender() {
        return sender;
    }

    public abstract String channel();
}
