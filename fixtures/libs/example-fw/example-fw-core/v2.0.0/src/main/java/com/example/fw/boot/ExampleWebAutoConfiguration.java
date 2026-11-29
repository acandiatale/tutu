package com.example.fw.boot;

import java.util.LinkedHashMap;
import java.util.Map;

import com.example.fw.mvc.ExampleJsonController;
import com.example.fw.mvc.ExampleLazyTransactionReleaseFilter;
import com.example.fw.mvc.ExampleSimpleController;
import com.example.fw.service.ExampleServiceManagerImpl;

import org.springframework.beans.factory.BeanFactory;
import org.springframework.boot.autoconfigure.AutoConfiguration;
import org.springframework.boot.autoconfigure.condition.AnyNestedCondition;
import org.springframework.boot.autoconfigure.condition.ConditionalOnClass;
import org.springframework.boot.autoconfigure.condition.ConditionalOnMissingBean;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.boot.autoconfigure.condition.ConditionalOnWebApplication;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Conditional;
import org.springframework.core.env.Environment;
import org.springframework.web.servlet.handler.SimpleUrlHandlerMapping;

/**
 * The web beans of a servlet web application: one {@link SimpleUrlHandlerMapping} named
 * {@code exampleHandlerMapping} for the two controllers ({@code example.web.mvc.*}, default {@code *.mvc};
 * {@code example.web.json.*}, default {@code *.json}; both on by default), and the lazy transaction filter behind
 * {@code example.web.filter.lazy-tx.enabled}. Each bean is registered only when no bean of that name exists.
 */
@AutoConfiguration(after = ExampleCoreAutoConfiguration.class)
@ConditionalOnWebApplication(type = ConditionalOnWebApplication.Type.SERVLET)
@ConditionalOnClass(name = "org.springframework.web.servlet.DispatcherServlet")
public class ExampleWebAutoConfiguration {

    public static final String HANDLER_MAPPING = "exampleHandlerMapping";
    public static final String SIMPLE_CONTROLLER = "exampleSimpleController";
    public static final String JSON_CONTROLLER = "exampleJsonController";
    public static final String LAZY_TX_FILTER = "exampleLazyTransactionReleaseFilter";

    @Bean(name = SIMPLE_CONTROLLER)
    @ConditionalOnMissingBean(name = SIMPLE_CONTROLLER)
    @ConditionalOnProperty(name = "example.web.mvc.enabled", havingValue = "true", matchIfMissing = true)
    ExampleSimpleController exampleSimpleController(BeanFactory beans) {
        ExampleSimpleController controller = new ExampleSimpleController();
        controller.setServiceManager(serviceManager(beans));
        return controller;
    }

    @Bean(name = JSON_CONTROLLER)
    @ConditionalOnMissingBean(name = JSON_CONTROLLER)
    @ConditionalOnProperty(name = "example.web.json.enabled", havingValue = "true", matchIfMissing = true)
    ExampleJsonController exampleJsonController(BeanFactory beans) {
        ExampleJsonController controller = new ExampleJsonController();
        controller.setServiceManager(serviceManager(beans));
        return controller;
    }

    @Bean(name = HANDLER_MAPPING)
    @ConditionalOnMissingBean(name = HANDLER_MAPPING)
    @Conditional(AnyControllerEnabled.class)
    SimpleUrlHandlerMapping exampleHandlerMapping(Environment env) {
        Map<String, Object> urls = new LinkedHashMap<>();
        if (ExampleSettings.flag(env, "web.mvc.enabled", true)) {
            urls.put(pattern(ExampleSettings.text(env, "web.mvc.url-pattern", "*.mvc")), SIMPLE_CONTROLLER);
        }
        if (ExampleSettings.flag(env, "web.json.enabled", true)) {
            urls.put(pattern(ExampleSettings.text(env, "web.json.url-pattern", "*.json")), JSON_CONTROLLER);
        }
        SimpleUrlHandlerMapping mapping = new SimpleUrlHandlerMapping(urls);
        mapping.setOrder(1);
        return mapping;
    }

    @Bean(name = LAZY_TX_FILTER)
    @ConditionalOnMissingBean(name = LAZY_TX_FILTER)
    @ConditionalOnProperty(name = "example.web.filter.lazy-tx.enabled", havingValue = "true")
    ExampleLazyTransactionReleaseFilter exampleLazyTransactionReleaseFilter() {
        return new ExampleLazyTransactionReleaseFilter();
    }

    /**
     * An extension pattern ({@code *.mvc}) matches at any depth, as the servlet mapping it replaces did:
     * {@code /**}{@code /*.mvc}. Any other pattern gets a leading slash when it has none.
     */
    static String pattern(String value) {
        if (value.startsWith("*.")) {
            return "/**/" + value;
        }
        return value.startsWith("/") ? value : "/" + value;
    }

    private static ExampleServiceManagerImpl serviceManager(BeanFactory beans) {
        if (!beans.containsBean(ExampleCoreAutoConfiguration.SERVICE_MANAGER)) {
            return null;
        }
        Object bean = beans.getBean(ExampleCoreAutoConfiguration.SERVICE_MANAGER);
        return bean instanceof ExampleServiceManagerImpl manager ? manager : null;
    }

    /** Matches when the mvc or the json controller is on. */
    static class AnyControllerEnabled extends AnyNestedCondition {

        AnyControllerEnabled() {
            super(ConfigurationPhase.REGISTER_BEAN);
        }

        @ConditionalOnProperty(name = "example.web.mvc.enabled", havingValue = "true", matchIfMissing = true)
        static class Mvc {
        }

        @ConditionalOnProperty(name = "example.web.json.enabled", havingValue = "true", matchIfMissing = true)
        static class Json {
        }
    }
}
