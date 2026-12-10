package com.example.travel.support;

/** Sends booking mails; the abstract bean baseNotifier and its child mailNotifier of context-booking.xml. */
public class MailNotifier {

    private String sender = "";
    private String subjectPrefix = "";

    public void setSender(String sender) {
        this.sender = sender;
    }

    public String getSender() {
        return sender;
    }

    public void setSubjectPrefix(String subjectPrefix) {
        this.subjectPrefix = subjectPrefix;
    }

    public String getSubjectPrefix() {
        return subjectPrefix;
    }
}
