package com.example.roster.support;

/** Plain class, bean rosterSettings of applicationContext.xml: carried. */
public class RosterSettings {
    private String title = "Roster";
    private int pageSize = 20;

    public String getTitle() {
        return title;
    }

    public void setTitle(String title) {
        this.title = title;
    }

    public int getPageSize() {
        return pageSize;
    }

    public void setPageSize(int pageSize) {
        this.pageSize = pageSize;
    }
}
