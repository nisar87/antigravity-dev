"""Generate 4 small git repos (C#, Kotlin, TypeScript, Python) with DI, async, events, dynamic refs, and tests.

Each repo has 20 files and a hand-written ground_truth.json mapping 5 symbols to their
true caller/impacted files (not derived from CRG).
"""

import json
import os
import shutil
import stat
import subprocess

DEFAULT_TRIAL_ROOT = os.path.join(
    os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
    "antigravity-dev-test",
    "crg-trial",
)


def _git(repo, *args):
    cp = subprocess.run(
        ["git", "-C", repo, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if cp.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed in {repo}: {cp.stderr.strip()}")
    return cp.stdout.strip()


def _rmtree(path):
    if not os.path.exists(path):
        return

    def _on_err(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onexc=_on_err)


def _write_tree(repo_dir, files_dict):
    _rmtree(repo_dir)
    os.makedirs(repo_dir, exist_ok=True)
    for rel_path, content in files_dict.items():
        full = os.path.join(repo_dir, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(content.lstrip("\n"))
    _git(repo_dir, "init")
    _git(repo_dir, "config", "user.name", "CRG Trial")
    _git(repo_dir, "config", "user.email", "crg-trial@example.invalid")
    _git(repo_dir, "add", "-A")
    _git(repo_dir, "commit", "-m", "Initial fixture commit")


def _csharp_spec():
    files = {
        "App.csproj": """
<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup>
    <OutputType>Exe</OutputType>
    <TargetFramework>net8.0</TargetFramework>
  </PropertyGroup>
</Project>
""",
        "src/models/Order.cs": """
namespace TrialApp.Models
{
    public class Order
    {
        public string Id { get; set; } = "";
        public decimal Amount { get; set; }
        public decimal TaxRate { get; set; }
    }
}
""",
        "src/contracts/IStorage.cs": """
using System.Threading.Tasks;
using TrialApp.Models;

namespace TrialApp.Contracts
{
    public interface IStorage
    {
        Task SaveAsync(Order order);
        Task<Order?> LoadAsync(string id);
    }
}
""",
        "src/contracts/INotifier.cs": """
using System.Threading.Tasks;

namespace TrialApp.Contracts
{
    public interface INotifier
    {
        Task NotifyAsync(string recipient, string message);
    }
}
""",
        "src/impl/SqlStorage.cs": """
using System.Collections.Generic;
using System.Threading.Tasks;
using TrialApp.Contracts;
using TrialApp.Models;

namespace TrialApp.Impl
{
    public class SqlStorage : IStorage
    {
        private readonly Dictionary<string, Order> _rows = new();

        public Task SaveAsync(Order order)
        {
            _rows[order.Id] = order;
            return Task.CompletedTask;
        }

        public Task<Order?> LoadAsync(string id)
        {
            _rows.TryGetValue(id, out var order);
            return Task.FromResult(order);
        }
    }
}
""",
        "src/impl/MemoryStorage.cs": """
using System.Collections.Concurrent;
using System.Threading.Tasks;
using TrialApp.Contracts;
using TrialApp.Models;

namespace TrialApp.Impl
{
    public class MemoryStorage : IStorage
    {
        private readonly ConcurrentDictionary<string, Order> _cache = new();

        public Task SaveAsync(Order order)
        {
            _cache[order.Id] = order;
            return Task.CompletedTask;
        }

        public Task<Order?> LoadAsync(string id)
        {
            _cache.TryGetValue(id, out var order);
            return Task.FromResult(order);
        }
    }
}
""",
        "src/impl/EmailNotifier.cs": """
using System.Collections.Generic;
using System.Threading.Tasks;
using TrialApp.Contracts;

namespace TrialApp.Impl
{
    public class EmailNotifier : INotifier
    {
        public List<string> Sent { get; } = new();

        public Task NotifyAsync(string recipient, string message)
        {
            Sent.Add($"{recipient}:{message}");
            return Task.CompletedTask;
        }
    }
}
""",
        "src/events/OrderEventBus.cs": """
using System;
using TrialApp.Models;

namespace TrialApp.Events
{
    public class OrderEventBus
    {
        public event Action<Order>? OrderCreated;

        public void PublishCreated(Order order)
        {
            OrderCreated?.Invoke(order);
        }
    }
}
""",
        "src/events/OrderAuditHandler.cs": """
using System.Collections.Generic;
using TrialApp.Models;

namespace TrialApp.Events
{
    public class OrderAuditHandler
    {
        public List<string> Events { get; } = new();

        public void HandleOrderCreated(Order order)
        {
            Events.Add(order.Id);
        }
    }
}
""",
        "src/utils/PriceCalculator.cs": """
namespace TrialApp.Utils
{
    public static class PriceCalculator
    {
        public static decimal CalculateTotal(decimal amount, decimal taxRate)
        {
            return amount + (amount * taxRate);
        }
    }
}
""",
        "src/utils/InvoiceBuilder.cs": """
using TrialApp.Models;

namespace TrialApp.Utils
{
    public class InvoiceBuilder
    {
        public string BuildLine(Order order)
        {
            var total = PriceCalculator.CalculateTotal(order.Amount, order.TaxRate);
            return $"{order.Id}:{total}";
        }
    }
}
""",
        "src/workers/OrderProcessor.cs": """
using System.Threading.Tasks;
using TrialApp.Contracts;
using TrialApp.Events;
using TrialApp.Models;
using TrialApp.Utils;

namespace TrialApp.Workers
{
    public class OrderProcessor
    {
        private readonly IStorage _storage;
        private readonly INotifier _notifier;
        private readonly OrderEventBus _bus;

        public OrderProcessor(IStorage storage, INotifier notifier, OrderEventBus bus)
        {
            _storage = storage;
            _notifier = notifier;
            _bus = bus;
        }

        public async Task<decimal> ProcessOrderAsync(Order order)
        {
            var total = PriceCalculator.CalculateTotal(order.Amount, order.TaxRate);
            await _storage.SaveAsync(order);
            await _notifier.NotifyAsync("ops@example.invalid", order.Id);
            _bus.PublishCreated(order);
            return total;
        }
    }
}
""",
        "src/plugins/AuditPlugin.cs": """
namespace TrialApp.Plugins
{
    public class AuditPlugin
    {
        public string ExecuteAudit(string orderId)
        {
            return $"audited:{orderId}";
        }
    }
}
""",
        "src/plugins/PluginLoader.cs": """
using System;
using System.Reflection;

namespace TrialApp.Plugins
{
    public class PluginLoader
    {
        public string RunDynamic(string typeName, string methodName, string arg)
        {
            var t = Type.GetType(typeName) ?? typeof(AuditPlugin);
            var instance = Activator.CreateInstance(t);
            MethodInfo? m = t.GetMethod(methodName);
            return (string)(m?.Invoke(instance, new object[] { arg }) ?? "");
        }
    }
}
""",
        "src/di/ServiceRegistry.cs": """
using System;
using System.Collections.Generic;
using TrialApp.Contracts;
using TrialApp.Events;
using TrialApp.Impl;
using TrialApp.Workers;

namespace TrialApp.DI
{
    public class ServiceRegistry
    {
        private readonly Dictionary<Type, Func<object>> _factories = new();

        public void RegisterDefaults()
        {
            var bus = new OrderEventBus();
            var handler = new OrderAuditHandler();
            bus.OrderCreated += handler.HandleOrderCreated;
            _factories[typeof(IStorage)] = () => new SqlStorage();
            _factories[typeof(INotifier)] = () => new EmailNotifier();
            _factories[typeof(OrderEventBus)] = () => bus;
            _factories[typeof(OrderProcessor)] = () => new OrderProcessor(
                (IStorage)_factories[typeof(IStorage)](),
                (INotifier)_factories[typeof(INotifier)](),
                (OrderEventBus)_factories[typeof(OrderEventBus)]()
            );
        }

        public T Resolve<T>() => (T)_factories[typeof(T)]();
    }
}
""",
        "src/api/OrderController.cs": """
using System.Threading.Tasks;
using TrialApp.Contracts;
using TrialApp.Models;
using TrialApp.Plugins;
using TrialApp.Workers;

namespace TrialApp.Api
{
    public class OrderController
    {
        private readonly OrderProcessor _processor;
        private readonly IStorage _storage;
        private readonly PluginLoader _plugins;

        public OrderController(OrderProcessor processor, IStorage storage, PluginLoader plugins)
        {
            _processor = processor;
            _storage = storage;
            _plugins = plugins;
        }

        public async Task<string> SubmitAsync(Order order)
        {
            await _processor.ProcessOrderAsync(order);
            await _storage.SaveAsync(order);
            return _plugins.RunDynamic("TrialApp.Plugins.AuditPlugin", "ExecuteAudit", order.Id);
        }
    }
}
""",
        "tests/OrderProcessorTest.cs": """
using System.Threading.Tasks;
using TrialApp.Events;
using TrialApp.Impl;
using TrialApp.Models;
using TrialApp.Workers;

namespace TrialApp.Tests
{
    public class OrderProcessorTest
    {
        public async Task TestProcess()
        {
            var storage = new MemoryStorage();
            var notifier = new EmailNotifier();
            var bus = new OrderEventBus();
            var proc = new OrderProcessor(storage, notifier, bus);
            var order = new Order { Id = "o1", Amount = 10m, TaxRate = 0.1m };
            await proc.ProcessOrderAsync(order);
            await storage.SaveAsync(order);
        }
    }
}
""",
        "tests/PriceCalculatorTest.cs": """
using TrialApp.Utils;

namespace TrialApp.Tests
{
    public class PriceCalculatorTest
    {
        public bool TestTotal()
        {
            return PriceCalculator.CalculateTotal(100m, 0.2m) == 120m;
        }
    }
}
""",
        "tests/PluginLoaderTest.cs": """
using TrialApp.Plugins;

namespace TrialApp.Tests
{
    public class PluginLoaderTest
    {
        public bool TestDynamic()
        {
            var loader = new PluginLoader();
            return loader.RunDynamic("TrialApp.Plugins.AuditPlugin", "ExecuteAudit", "x1") == "audited:x1";
        }
    }
}
""",
        "tests/EventBusTest.cs": """
using TrialApp.Events;
using TrialApp.Models;

namespace TrialApp.Tests
{
    public class EventBusTest
    {
        public bool TestEvent()
        {
            var bus = new OrderEventBus();
            var handler = new OrderAuditHandler();
            bus.OrderCreated += handler.HandleOrderCreated;
            bus.PublishCreated(new Order { Id = "e1" });
            return handler.Events.Count == 1;
        }
    }
}
""",
    }
    gt = {
        "language": "csharp",
        "symbols": [
            {
                "symbol": "SaveAsync",
                "category": "di",
                "definition_file": "src/contracts/IStorage.cs",
                "true_caller_files": [
                    "src/api/OrderController.cs",
                    "src/impl/MemoryStorage.cs",
                    "src/impl/SqlStorage.cs",
                    "src/workers/OrderProcessor.cs",
                    "tests/OrderProcessorTest.cs",
                ],
            },
            {
                "symbol": "ProcessOrderAsync",
                "category": "async",
                "definition_file": "src/workers/OrderProcessor.cs",
                "true_caller_files": [
                    "src/api/OrderController.cs",
                    "tests/OrderProcessorTest.cs",
                ],
            },
            {
                "symbol": "HandleOrderCreated",
                "category": "event_handler",
                "definition_file": "src/events/OrderAuditHandler.cs",
                "true_caller_files": [
                    "src/di/ServiceRegistry.cs",
                    "tests/EventBusTest.cs",
                ],
            },
            {
                "symbol": "ExecuteAudit",
                "category": "dynamic_ref",
                "definition_file": "src/plugins/AuditPlugin.cs",
                "true_caller_files": [
                    "src/api/OrderController.cs",
                    "src/plugins/PluginLoader.cs",
                    "tests/PluginLoaderTest.cs",
                ],
            },
            {
                "symbol": "CalculateTotal",
                "category": "direct",
                "definition_file": "src/utils/PriceCalculator.cs",
                "true_caller_files": [
                    "src/utils/InvoiceBuilder.cs",
                    "src/workers/OrderProcessor.cs",
                    "tests/PriceCalculatorTest.cs",
                ],
            },
        ],
    }
    return files, gt


def _kotlin_spec():
    files = {
        "build.gradle.kts": """
plugins {
    kotlin("jvm") version "2.0.0"
}
""",
        "src/models/Order.kt": """
package trial.models

data class Order(val id: String, val amount: Double, val taxRate: Double)
""",
        "src/contracts/Storage.kt": """
package trial.contracts

import trial.models.Order

interface Storage {
    suspend fun saveAsync(order: Order)
    suspend fun loadAsync(id: String): Order?
}
""",
        "src/contracts/Notifier.kt": """
package trial.contracts

interface Notifier {
    suspend fun notifyAsync(recipient: String, message: String)
}
""",
        "src/impl/SqlStorage.kt": """
package trial.impl

import trial.contracts.Storage
import trial.models.Order

class SqlStorage : Storage {
    private val rows = mutableMapOf<String, Order>()

    override suspend fun saveAsync(order: Order) {
        rows[order.id] = order
    }

    override suspend fun loadAsync(id: String): Order? = rows[id]
}
""",
        "src/impl/MemoryStorage.kt": """
package trial.impl

import trial.contracts.Storage
import trial.models.Order

class MemoryStorage : Storage {
    private val cache = mutableMapOf<String, Order>()

    override suspend fun saveAsync(order: Order) {
        cache[order.id] = order
    }

    override suspend fun loadAsync(id: String): Order? = cache[id]
}
""",
        "src/impl/EmailNotifier.kt": """
package trial.impl

import trial.contracts.Notifier

class EmailNotifier : Notifier {
    val sent = mutableListOf<String>()

    override suspend fun notifyAsync(recipient: String, message: String) {
        sent.add("$recipient:$message")
    }
}
""",
        "src/events/OrderEventBus.kt": """
package trial.events

import trial.models.Order

class OrderEventBus {
    private val listeners = mutableListOf<(Order) -> Unit>()

    fun onOrderCreated(listener: (Order) -> Unit) {
        listeners.add(listener)
    }

    fun publishCreated(order: Order) {
        listeners.forEach { it(order) }
    }
}
""",
        "src/events/OrderAuditHandler.kt": """
package trial.events

import trial.models.Order

class OrderAuditHandler {
    val events = mutableListOf<String>()

    fun handleOrderCreated(order: Order) {
        events.add(order.id)
    }
}
""",
        "src/utils/PriceCalculator.kt": """
package trial.utils

object PriceCalculator {
    fun calculateTotal(amount: Double, taxRate: Double): Double {
        return amount + (amount * taxRate)
    }
}
""",
        "src/utils/InvoiceBuilder.kt": """
package trial.utils

import trial.models.Order

class InvoiceBuilder {
    fun buildLine(order: Order): String {
        val total = PriceCalculator.calculateTotal(order.amount, order.taxRate)
        return "${order.id}:$total"
    }
}
""",
        "src/workers/OrderProcessor.kt": """
package trial.workers

import trial.contracts.Notifier
import trial.contracts.Storage
import trial.events.OrderEventBus
import trial.models.Order
import trial.utils.PriceCalculator

class OrderProcessor(
    private val storage: Storage,
    private val notifier: Notifier,
    private val bus: OrderEventBus,
) {
    suspend fun processOrderAsync(order: Order): Double {
        val total = PriceCalculator.calculateTotal(order.amount, order.taxRate)
        storage.saveAsync(order)
        notifier.notifyAsync("ops@example.invalid", order.id)
        bus.publishCreated(order)
        return total
    }
}
""",
        "src/plugins/AuditPlugin.kt": """
package trial.plugins

class AuditPlugin {
    fun executeAudit(orderId: String): String = "audited:$orderId"
}
""",
        "src/plugins/PluginLoader.kt": """
package trial.plugins

class PluginLoader {
    fun runDynamic(className: String, methodName: String, arg: String): String {
        val cls = Class.forName(className)
        val instance = cls.getDeclaredConstructor().newInstance()
        val method = cls.getMethod(methodName, String::class.java)
        return method.invoke(instance, arg) as String
    }
}
""",
        "src/di/ServiceRegistry.kt": """
package trial.di

import trial.contracts.Notifier
import trial.contracts.Storage
import trial.events.OrderAuditHandler
import trial.events.OrderEventBus
import trial.impl.EmailNotifier
import trial.impl.SqlStorage
import trial.workers.OrderProcessor

class ServiceRegistry {
    private val singletons = mutableMapOf<String, () -> Any>()

    fun registerDefaults() {
        val bus = OrderEventBus()
        val handler = OrderAuditHandler()
        bus.onOrderCreated { ev -> handler.handleOrderCreated(ev) }
        singletons["Storage"] = { SqlStorage() }
        singletons["Notifier"] = { EmailNotifier() }
        singletons["OrderEventBus"] = { bus }
        singletons["OrderProcessor"] = {
            OrderProcessor(
                singletons["Storage"]!!.invoke() as Storage,
                singletons["Notifier"]!!.invoke() as Notifier,
                singletons["OrderEventBus"]!!.invoke() as OrderEventBus,
            )
        }
    }
}
""",
        "src/api/OrderController.kt": """
package trial.api

import trial.contracts.Storage
import trial.models.Order
import trial.plugins.PluginLoader
import trial.workers.OrderProcessor

class OrderController(
    private val processor: OrderProcessor,
    private val storage: Storage,
    private val plugins: PluginLoader,
) {
    suspend fun submitAsync(order: Order): String {
        processor.processOrderAsync(order)
        storage.saveAsync(order)
        return plugins.runDynamic("trial.plugins.AuditPlugin", "executeAudit", order.id)
    }
}
""",
        "tests/OrderProcessorTest.kt": """
package trial.tests

import trial.events.OrderEventBus
import trial.impl.EmailNotifier
import trial.impl.MemoryStorage
import trial.models.Order
import trial.workers.OrderProcessor

class OrderProcessorTest {
    suspend fun testProcess() {
        val storage = MemoryStorage()
        val proc = OrderProcessor(storage, EmailNotifier(), OrderEventBus())
        val order = Order("o1", 10.0, 0.1)
        proc.processOrderAsync(order)
        storage.saveAsync(order)
    }
}
""",
        "tests/PriceCalculatorTest.kt": """
package trial.tests

import trial.utils.PriceCalculator

class PriceCalculatorTest {
    fun testTotal(): Boolean = PriceCalculator.calculateTotal(100.0, 0.2) == 120.0
}
""",
        "tests/PluginLoaderTest.kt": """
package trial.tests

import trial.plugins.PluginLoader

class PluginLoaderTest {
    fun testDynamic(): Boolean {
        val loader = PluginLoader()
        return loader.runDynamic("trial.plugins.AuditPlugin", "executeAudit", "x1") == "audited:x1"
    }
}
""",
        "tests/EventBusTest.kt": """
package trial.tests

import trial.events.OrderAuditHandler
import trial.events.OrderEventBus
import trial.models.Order

class EventBusTest {
    fun testEvent(): Boolean {
        val bus = OrderEventBus()
        val handler = OrderAuditHandler()
        bus.onOrderCreated { ev -> handler.handleOrderCreated(ev) }
        bus.publishCreated(Order("e1", 1.0, 0.0))
        return handler.events.size == 1
    }
}
""",
    }
    gt = {
        "language": "kotlin",
        "symbols": [
            {
                "symbol": "saveAsync",
                "category": "di",
                "definition_file": "src/contracts/Storage.kt",
                "true_caller_files": [
                    "src/api/OrderController.kt",
                    "src/impl/MemoryStorage.kt",
                    "src/impl/SqlStorage.kt",
                    "src/workers/OrderProcessor.kt",
                    "tests/OrderProcessorTest.kt",
                ],
            },
            {
                "symbol": "processOrderAsync",
                "category": "async",
                "definition_file": "src/workers/OrderProcessor.kt",
                "true_caller_files": [
                    "src/api/OrderController.kt",
                    "tests/OrderProcessorTest.kt",
                ],
            },
            {
                "symbol": "handleOrderCreated",
                "category": "event_handler",
                "definition_file": "src/events/OrderAuditHandler.kt",
                "true_caller_files": [
                    "src/di/ServiceRegistry.kt",
                    "tests/EventBusTest.kt",
                ],
            },
            {
                "symbol": "executeAudit",
                "category": "dynamic_ref",
                "definition_file": "src/plugins/AuditPlugin.kt",
                "true_caller_files": [
                    "src/api/OrderController.kt",
                    "src/plugins/PluginLoader.kt",
                    "tests/PluginLoaderTest.kt",
                ],
            },
            {
                "symbol": "calculateTotal",
                "category": "direct",
                "definition_file": "src/utils/PriceCalculator.kt",
                "true_caller_files": [
                    "src/utils/InvoiceBuilder.kt",
                    "src/workers/OrderProcessor.kt",
                    "tests/PriceCalculatorTest.kt",
                ],
            },
        ],
    }
    return files, gt


def _typescript_spec():
    files = {
        "package.json": """
{
  "name": "crg-trial-ts",
  "version": "1.0.0",
  "type": "module"
}
""",
        "src/models/order.ts": """
export interface Order {
  id: string;
  amount: number;
  taxRate: number;
}
""",
        "src/contracts/storage.ts": """
import { Order } from "../models/order";

export interface Storage {
  saveAsync(order: Order): Promise<void>;
  loadAsync(id: string): Promise<Order | undefined>;
}
""",
        "src/contracts/notifier.ts": """
export interface Notifier {
  notifyAsync(recipient: string, message: string): Promise<void>;
}
""",
        "src/impl/sqlStorage.ts": """
import { Storage } from "../contracts/storage";
import { Order } from "../models/order";

export class SqlStorage implements Storage {
  private rows = new Map<string, Order>();

  async saveAsync(order: Order): Promise<void> {
    this.rows.set(order.id, order);
  }

  async loadAsync(id: string): Promise<Order | undefined> {
    return this.rows.get(id);
  }
}
""",
        "src/impl/memoryStorage.ts": """
import { Storage } from "../contracts/storage";
import { Order } from "../models/order";

export class MemoryStorage implements Storage {
  private cache = new Map<string, Order>();

  async saveAsync(order: Order): Promise<void> {
    this.cache.set(order.id, order);
  }

  async loadAsync(id: string): Promise<Order | undefined> {
    return this.cache.get(id);
  }
}
""",
        "src/impl/emailNotifier.ts": """
import { Notifier } from "../contracts/notifier";

export class EmailNotifier implements Notifier {
  public sent: string[] = [];

  async notifyAsync(recipient: string, message: string): Promise<void> {
    this.sent.push(`${recipient}:${message}`);
  }
}
""",
        "src/events/orderEventBus.ts": """
import { EventEmitter } from "events";
import { Order } from "../models/order";

export class OrderEventBus extends EventEmitter {
  publishCreated(order: Order): void {
    this.emit("orderCreated", order);
  }
}
""",
        "src/events/orderAuditHandler.ts": """
import { Order } from "../models/order";

export class OrderAuditHandler {
  public events: string[] = [];

  handleOrderCreated(order: Order): void {
    this.events.push(order.id);
  }
}
""",
        "src/utils/priceCalculator.ts": """
export function calculateTotal(amount: number, taxRate: number): number {
  return amount + amount * taxRate;
}
""",
        "src/utils/invoiceBuilder.ts": """
import { Order } from "../models/order";
import { calculateTotal } from "./priceCalculator";

export class InvoiceBuilder {
  buildLine(order: Order): string {
    const total = calculateTotal(order.amount, order.taxRate);
    return `${order.id}:${total}`;
  }
}
""",
        "src/workers/orderProcessor.ts": """
import { Notifier } from "../contracts/notifier";
import { Storage } from "../contracts/storage";
import { OrderEventBus } from "../events/orderEventBus";
import { Order } from "../models/order";
import { calculateTotal } from "../utils/priceCalculator";

export class OrderProcessor {
  constructor(
    private readonly storage: Storage,
    private readonly notifier: Notifier,
    private readonly bus: OrderEventBus
  ) {}

  async processOrder(order: Order): Promise<number> {
    const total = calculateTotal(order.amount, order.taxRate);
    await this.storage.saveAsync(order);
    await this.notifier.notifyAsync("ops@example.invalid", order.id);
    this.bus.publishCreated(order);
    return total;
  }
}
""",
        "src/plugins/auditPlugin.ts": """
export function executeAudit(orderId: string): string {
  return `audited:${orderId}`;
}
""",
        "src/plugins/pluginLoader.ts": """
export class PluginLoader {
  async runDynamic(modulePath: string, fnName: string, arg: string): Promise<string> {
    const mod: Record<string, (x: string) => string> = await import(modulePath);
    return mod[fnName](arg);
  }
}
""",
        "src/di/serviceRegistry.ts": """
import { OrderAuditHandler } from "../events/orderAuditHandler";
import { OrderEventBus } from "../events/orderEventBus";
import { EmailNotifier } from "../impl/emailNotifier";
import { SqlStorage } from "../impl/sqlStorage";
import { OrderProcessor } from "../workers/orderProcessor";

export class ServiceRegistry {
  private factories = new Map<string, () => unknown>();

  registerDefaults(): void {
    const bus = new OrderEventBus();
    const handler = new OrderAuditHandler();
    bus.on("orderCreated", (ev) => handler.handleOrderCreated(ev));
    this.factories.set("Storage", () => new SqlStorage());
    this.factories.set("Notifier", () => new EmailNotifier());
    this.factories.set("OrderEventBus", () => bus);
    this.factories.set(
      "OrderProcessor",
      () =>
        new OrderProcessor(
          this.factories.get("Storage")!() as SqlStorage,
          this.factories.get("Notifier")!() as EmailNotifier,
          bus
        )
    );
  }
}
""",
        "src/api/orderController.ts": """
import { Storage } from "../contracts/storage";
import { Order } from "../models/order";
import { PluginLoader } from "../plugins/pluginLoader";
import { OrderProcessor } from "../workers/orderProcessor";

export class OrderController {
  constructor(
    private readonly processor: OrderProcessor,
    private readonly storage: Storage,
    private readonly plugins: PluginLoader
  ) {}

  async submit(order: Order): Promise<string> {
    await this.processor.processOrder(order);
    await this.storage.saveAsync(order);
    return this.plugins.runDynamic("../plugins/auditPlugin", "executeAudit", order.id);
  }
}
""",
        "tests/orderProcessor.test.ts": """
import { OrderEventBus } from "../src/events/orderEventBus";
import { EmailNotifier } from "../src/impl/emailNotifier";
import { MemoryStorage } from "../src/impl/memoryStorage";
import { OrderProcessor } from "../src/workers/orderProcessor";

export async function testProcess(): Promise<void> {
  const storage = new MemoryStorage();
  const proc = new OrderProcessor(storage, new EmailNotifier(), new OrderEventBus());
  const order = { id: "o1", amount: 10, taxRate: 0.1 };
  await proc.processOrder(order);
  await storage.saveAsync(order);
}
""",
        "tests/priceCalculator.test.ts": """
import { calculateTotal } from "../src/utils/priceCalculator";

export function testTotal(): boolean {
  return calculateTotal(100, 0.2) === 120;
}
""",
        "tests/pluginLoader.test.ts": """
import { PluginLoader } from "../src/plugins/pluginLoader";

export async function testDynamic(): Promise<boolean> {
  const loader = new PluginLoader();
  return (await loader.runDynamic("../src/plugins/auditPlugin", "executeAudit", "x1")) === "audited:x1";
}
""",
        "tests/eventBus.test.ts": """
import { OrderAuditHandler } from "../src/events/orderAuditHandler";
import { OrderEventBus } from "../src/events/orderEventBus";

export function testEvent(): boolean {
  const bus = new OrderEventBus();
  const handler = new OrderAuditHandler();
  bus.on("orderCreated", (ev) => handler.handleOrderCreated(ev));
  bus.publishCreated({ id: "e1", amount: 1, taxRate: 0 });
  return handler.events.length === 1;
}
""",
    }
    gt = {
        "language": "typescript",
        "symbols": [
            {
                "symbol": "saveAsync",
                "category": "di",
                "definition_file": "src/contracts/storage.ts",
                "true_caller_files": [
                    "src/api/orderController.ts",
                    "src/impl/memoryStorage.ts",
                    "src/impl/sqlStorage.ts",
                    "src/workers/orderProcessor.ts",
                    "tests/orderProcessor.test.ts",
                ],
            },
            {
                "symbol": "processOrder",
                "category": "async",
                "definition_file": "src/workers/orderProcessor.ts",
                "true_caller_files": [
                    "src/api/orderController.ts",
                    "tests/orderProcessor.test.ts",
                ],
            },
            {
                "symbol": "handleOrderCreated",
                "category": "event_handler",
                "definition_file": "src/events/orderAuditHandler.ts",
                "true_caller_files": [
                    "src/di/serviceRegistry.ts",
                    "tests/eventBus.test.ts",
                ],
            },
            {
                "symbol": "executeAudit",
                "category": "dynamic_ref",
                "definition_file": "src/plugins/auditPlugin.ts",
                "true_caller_files": [
                    "src/api/orderController.ts",
                    "src/plugins/pluginLoader.ts",
                    "tests/pluginLoader.test.ts",
                ],
            },
            {
                "symbol": "calculateTotal",
                "category": "direct",
                "definition_file": "src/utils/priceCalculator.ts",
                "true_caller_files": [
                    "src/utils/invoiceBuilder.ts",
                    "src/workers/orderProcessor.ts",
                    "tests/priceCalculator.test.ts",
                ],
            },
        ],
    }
    return files, gt


def _python_spec():
    files = {
        "pyproject.toml": """
[project]
name = "crg-trial-py"
version = "0.1.0"
""",
        "src/models/order.py": """
from dataclasses import dataclass


@dataclass
class Order:
    id: str
    amount: float
    tax_rate: float
""",
        "src/contracts/storage.py": """
from typing import Protocol
from src.models.order import Order


class Storage(Protocol):
    async def save_async(self, order: Order) -> None: ...
    async def load_async(self, order_id: str) -> Order | None: ...
""",
        "src/contracts/notifier.py": """
from typing import Protocol


class Notifier(Protocol):
    async def notify_async(self, recipient: str, message: str) -> None: ...
""",
        "src/impl/sql_storage.py": """
from src.contracts.storage import Storage
from src.models.order import Order


class SqlStorage(Storage):
    def __init__(self) -> None:
        self._rows: dict[str, Order] = {}

    async def save_async(self, order: Order) -> None:
        self._rows[order.id] = order

    async def load_async(self, order_id: str) -> Order | None:
        return self._rows.get(order_id)
""",
        "src/impl/memory_storage.py": """
from src.contracts.storage import Storage
from src.models.order import Order


class MemoryStorage(Storage):
    def __init__(self) -> None:
        self._cache: dict[str, Order] = {}

    async def save_async(self, order: Order) -> None:
        self._cache[order.id] = order

    async def load_async(self, order_id: str) -> Order | None:
        return self._cache.get(order_id)
""",
        "src/impl/email_notifier.py": """
from src.contracts.notifier import Notifier


class EmailNotifier(Notifier):
    def __init__(self) -> None:
        self.sent: list[str] = []

    async def notify_async(self, recipient: str, message: str) -> None:
        self.sent.append(f"{recipient}:{message}")
""",
        "src/events/order_event_bus.py": """
from collections import defaultdict
from typing import Callable
from src.models.order import Order


class OrderEventBus:
    def __init__(self) -> None:
        self._callbacks: dict[str, list[Callable[[Order], None]]] = defaultdict(list)

    def register(self, event_name: str, callback: Callable[[Order], None]) -> None:
        self._callbacks[event_name].append(callback)

    def publish_created(self, order: Order) -> None:
        for cb in self._callbacks["order_created"]:
            cb(order)
""",
        "src/events/order_audit_handler.py": """
from src.models.order import Order


class OrderAuditHandler:
    def __init__(self) -> None:
        self.events: list[str] = []

    def handle_order_created(self, order: Order) -> None:
        self.events.append(order.id)
""",
        "src/utils/price_calculator.py": """
def calculate_total(amount: float, tax_rate: float) -> float:
    return amount + (amount * tax_rate)
""",
        "src/utils/invoice_builder.py": """
from src.models.order import Order
from src.utils.price_calculator import calculate_total


class InvoiceBuilder:
    def build_line(self, order: Order) -> str:
        total = calculate_total(order.amount, order.tax_rate)
        return f"{order.id}:{total}"
""",
        "src/workers/order_processor.py": """
from src.contracts.notifier import Notifier
from src.contracts.storage import Storage
from src.events.order_event_bus import OrderEventBus
from src.models.order import Order
from src.utils.price_calculator import calculate_total


class OrderProcessor:
    def __init__(self, storage: Storage, notifier: Notifier, bus: OrderEventBus) -> None:
        self._storage = storage
        self._notifier = notifier
        self._bus = bus

    async def process_order(self, order: Order) -> float:
        total = calculate_total(order.amount, order.tax_rate)
        await self._storage.save_async(order)
        await self._notifier.notify_async("ops@example.invalid", order.id)
        self._bus.publish_created(order)
        return total
""",
        "src/plugins/audit_plugin.py": """
def execute_audit(order_id: str) -> str:
    return f"audited:{order_id}"
""",
        "src/plugins/plugin_loader.py": """
import importlib


class PluginLoader:
    def run_dynamic(self, module_name: str, fn_name: str, arg: str) -> str:
        mod = importlib.import_module(module_name)
        fn = getattr(mod, fn_name)
        return fn(arg)
""",
        "src/di/service_registry.py": """
from src.events.order_audit_handler import OrderAuditHandler
from src.events.order_event_bus import OrderEventBus
from src.impl.email_notifier import EmailNotifier
from src.impl.sql_storage import SqlStorage
from src.workers.order_processor import OrderProcessor


class ServiceRegistry:
    def __init__(self) -> None:
        self._factories: dict[str, object] = {}

    def register_defaults(self) -> None:
        bus = OrderEventBus()
        handler = OrderAuditHandler()
        bus.register("order_created", handler.handle_order_created)
        self._factories["storage"] = lambda: SqlStorage()
        self._factories["notifier"] = lambda: EmailNotifier()
        self._factories["bus"] = lambda: bus
        self._factories["processor"] = lambda: OrderProcessor(
            self._factories["storage"](),
            self._factories["notifier"](),
            bus,
        )
""",
        "src/api/order_controller.py": """
from src.contracts.storage import Storage
from src.models.order import Order
from src.plugins.plugin_loader import PluginLoader
from src.workers.order_processor import OrderProcessor


class OrderController:
    def __init__(self, processor: OrderProcessor, storage: Storage, plugins: PluginLoader) -> None:
        self._processor = processor
        self._storage = storage
        self._plugins = plugins

    async def submit(self, order: Order) -> str:
        await self._processor.process_order(order)
        await self._storage.save_async(order)
        return self._plugins.run_dynamic("src.plugins.audit_plugin", "execute_audit", order.id)
""",
        "tests/test_order_processor.py": """
from src.events.order_event_bus import OrderEventBus
from src.impl.email_notifier import EmailNotifier
from src.impl.memory_storage import MemoryStorage
from src.models.order import Order
from src.workers.order_processor import OrderProcessor


async def test_process() -> None:
    storage = MemoryStorage()
    proc = OrderProcessor(storage, EmailNotifier(), OrderEventBus())
    order = Order(id="o1", amount=10.0, tax_rate=0.1)
    await proc.process_order(order)
    await storage.save_async(order)
""",
        "tests/test_price_calculator.py": """
from src.utils.price_calculator import calculate_total


def test_total() -> None:
    assert calculate_total(100.0, 0.2) == 120.0
""",
        "tests/test_plugin_loader.py": """
from src.plugins.plugin_loader import PluginLoader


def test_dynamic() -> None:
    loader = PluginLoader()
    assert loader.run_dynamic("src.plugins.audit_plugin", "execute_audit", "x1") == "audited:x1"
""",
        "tests/test_event_bus.py": """
from src.events.order_audit_handler import OrderAuditHandler
from src.events.order_event_bus import OrderEventBus
from src.models.order import Order


def test_event() -> None:
    bus = OrderEventBus()
    handler = OrderAuditHandler()
    bus.register("order_created", handler.handle_order_created)
    bus.publish_created(Order(id="e1", amount=1.0, tax_rate=0.0))
    assert len(handler.events) == 1
""",
    }
    gt = {
        "language": "python",
        "symbols": [
            {
                "symbol": "save_async",
                "category": "di",
                "definition_file": "src/contracts/storage.py",
                "true_caller_files": [
                    "src/api/order_controller.py",
                    "src/impl/memory_storage.py",
                    "src/impl/sql_storage.py",
                    "src/workers/order_processor.py",
                    "tests/test_order_processor.py",
                ],
            },
            {
                "symbol": "process_order",
                "category": "async",
                "definition_file": "src/workers/order_processor.py",
                "true_caller_files": [
                    "src/api/order_controller.py",
                    "tests/test_order_processor.py",
                ],
            },
            {
                "symbol": "handle_order_created",
                "category": "event_handler",
                "definition_file": "src/events/order_audit_handler.py",
                "true_caller_files": [
                    "src/di/service_registry.py",
                    "tests/test_event_bus.py",
                ],
            },
            {
                "symbol": "execute_audit",
                "category": "dynamic_ref",
                "definition_file": "src/plugins/audit_plugin.py",
                "true_caller_files": [
                    "src/api/order_controller.py",
                    "src/plugins/plugin_loader.py",
                    "tests/test_plugin_loader.py",
                ],
            },
            {
                "symbol": "calculate_total",
                "category": "direct",
                "definition_file": "src/utils/price_calculator.py",
                "true_caller_files": [
                    "src/utils/invoice_builder.py",
                    "src/workers/order_processor.py",
                    "tests/test_price_calculator.py",
                ],
            },
        ],
    }
    return files, gt


SPECS = {
    "csharp": _csharp_spec,
    "kotlin": _kotlin_spec,
    "typescript": _typescript_spec,
    "python": _python_spec,
}


def generate_all(trial_root=DEFAULT_TRIAL_ROOT):
    """Create all 4 fixture git repos under <trial_root>/fixtures/<lang> and return metadata."""
    fixtures_root = os.path.join(trial_root, "fixtures")
    os.makedirs(fixtures_root, exist_ok=True)
    result = {}
    for lang, builder in SPECS.items():
        files, gt = builder()
        repo_dir = os.path.join(fixtures_root, lang)
        _write_tree(repo_dir, files)
        gt_path = os.path.join(os.path.dirname(__file__), "ground_truth", f"{lang}.json")
        os.makedirs(os.path.dirname(gt_path), exist_ok=True)
        with open(gt_path, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(gt, fh, indent=2)
            fh.write("\n")
        result[lang] = {
            "repo_dir": repo_dir,
            "file_count": len(files),
            "ground_truth_path": gt_path,
        }
    return result


if __name__ == "__main__":
    info = generate_all()
    print(json.dumps(info, indent=2))
