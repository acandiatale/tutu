package com.example.desk.web;

import com.example.desk.service.MaskingService;
import javax.servlet.http.HttpServletRequest;

/** Does not use the framework; refers to MaskingService, which does. Bean maskedUserResolver: property masking. */
public class MaskedUserResolver {
    private MaskingService masking;

    public void setMasking(MaskingService masking) {
        this.masking = masking;
    }

    public String maskedUser(HttpServletRequest request) {
        return masking.mask(request.getRemoteUser());
    }
}
