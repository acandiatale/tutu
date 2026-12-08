package com.example.desk.web;

import com.example.fw.core.FwResult;
import com.example.fw.core.FwStrings;

/**
 * Called by the framework itself: the framework's service chain calls before(user) ahead of every service call and
 * stops the call when the result is not OK. Nothing in the project calls it. Bean loginCheckHook: property headerName.
 */
public class LoginCheckHook {
    private String headerName = "X-User";

    public void setHeaderName(String headerName) {
        this.headerName = headerName;
    }

    public String getHeaderName() {
        return headerName;
    }

    public FwResult<String> before(String user) {
        if (FwStrings.isBlank(user)) {
            return FwResult.fail("LOGIN");
        }
        return FwResult.ok(user.trim());
    }
}
