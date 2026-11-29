package com.example.fw.mvc;

import java.io.IOException;
import java.nio.charset.StandardCharsets;

import com.example.fw.service.ExampleServiceManagerImpl;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;

import org.springframework.web.servlet.ModelAndView;
import org.springframework.web.servlet.mvc.Controller;

/** Answers {@code *.json} addresses with a JSON body. */
public class ExampleJsonController implements Controller {

    private ExampleServiceManagerImpl serviceManager;
    private String viewPage = "";

    @Override
    public ModelAndView handleRequest(HttpServletRequest request, HttpServletResponse response) throws IOException {
        response.setContentType("application/json");
        response.setCharacterEncoding(StandardCharsets.UTF_8.name());
        response.getWriter().write("{\"result\":\"OK\"}");
        return null;
    }

    public ExampleServiceManagerImpl getServiceManager() {
        return serviceManager;
    }

    public void setServiceManager(ExampleServiceManagerImpl serviceManager) {
        this.serviceManager = serviceManager;
    }

    public String getViewPage() {
        return viewPage;
    }

    public void setViewPage(String viewPage) {
        this.viewPage = viewPage == null ? "" : viewPage;
    }
}
