package com.example.roster.service;

import javax.annotation.Resource;

import org.springframework.stereotype.Service;

import com.example.roster.support.RosterSettings;

/** Plain service found by the component-scan of applicationContext.xml (no framework type): carried. */
@Service
public class MemberService {

    @Resource(name = "rosterSettings")
    private RosterSettings settings;

    public String title() {
        return settings.getTitle();
    }
}
