package com.example.shop.support;

/** C10: extends AbstractNotifier. XML bean emailNotifier (parent baseNotifier). */
public class EmailNotifier extends AbstractNotifier {
    private String subjectPrefix;

    public void setSubjectPrefix(String subjectPrefix) {
        this.subjectPrefix = subjectPrefix;
    }

    public String getSubjectPrefix() {
        return subjectPrefix;
    }

    @Override
    public String channel() {
        return "email";
    }
}
